"""Generating one piece of teaching material for one planned class.

This module builds the grounding block, calls the model through the existing
`llm_client` (so it inherits the provider fallback, retry and backoff already in this
codebase), validates the answer against the schema for that material kind, and reports
which provider and model actually produced it.

It does not touch the database and does not write files. `class_material_service`
owns the row, the status transitions and the .pptx on disk. Keeping generation pure
means it can be tested without a database and retried without side effects.
"""
import logging

from pydantic import ValidationError

from app.ai.llm.llm_client import llm_client, record_calls
from app.ai.materials.prompts import CONTEXT, PROMPT_VERSION, PROMPTS
from app.schemas.class_material import MATERIAL_SCHEMAS

logger = logging.getLogger(__name__)

# Longer than the planner: a deck or a set of teaching notes is the largest single
# generation in the product, and failing a teacher at 60 seconds only to succeed on a
# manual retry is worse than waiting.
TIMEOUTS = {"ppt": 150, "notes": 150, "assignment": 120}
DEFAULT_TIMEOUT = 90
COMPLETION_LIMITS = {"ppt": 8000, "notes": 8000, "assignment": 6000}
DEFAULT_COMPLETION_LIMIT = 5000


class UnusableMaterial(ValueError):
    """The model's answer did not fit the schema for this kind of material."""


def academic_level(course) -> str:
    """A plain description of who is in the room.

    Derived from what the course actually records rather than guessed. An unset term
    gives the honest default instead of inventing a year of study.
    """
    parts = []
    if course.department:
        parts.append(course.department)
    if course.semester:
        parts.append(course.semester)
    if not parts:
        return "undergraduate level, year unspecified"
    return ", ".join(parts)


def build_context(course, planned_class, topics, unit_titles, total_classes) -> str:
    """The grounding block every material prompt shares."""
    topic_lines = []
    for item in topics:
        line = f"- {item.title}"
        if getattr(item, "number", None):
            line += f" (numbered {item.number})"
        if getattr(item, "description", None):
            line += f": {item.description[:400]}"
        topic_lines.append(line)
    if not topic_lines:
        topic_lines.append(
            "- (No syllabus topics are allocated to this class. Do not invent any; "
            "produce material for the class title only and say so.)"
        )

    objectives = planned_class.objectives or []
    return CONTEXT.format(
        course_name=course.name,
        course_code=course.code or "not stated",
        semester=course.semester or "not stated",
        department=course.department or "not stated",
        level=academic_level(course),
        sequence=planned_class.sequence,
        total_classes=total_classes,
        class_title=planned_class.title,
        kind=planned_class.kind,
        duration=planned_class.duration_minutes,
        unit_titles="; ".join(unit_titles) or "not stated",
        topics="\n".join(topic_lines),
        objectives="\n".join(f"- {text}" for text in objectives)
        or "- (None recorded. Infer them from the topics above.)",
    )


def describe_class(item) -> str:
    """One line naming a neighbouring class and what it covers.

    The deck's recap and next-class slides need to know what came before and what comes
    after, or they invent it. Shared with the teaching document for the same reason.
    """
    if item is None:
        return "There is no such class in the plan."
    titles = [
        link.syllabus_topic.title for link in getattr(item, "topics", [])
        if getattr(link, "syllabus_topic", None)
    ]
    return (f'Class {item.sequence}, "{item.title}"'
            + (f", which covers: {', '.join(titles[:12])}." if titles else "."))


def generate_material(kind: str, course, planned_class, topics, unit_titles,
                      total_classes: int, previous_class=None,
                      next_class=None) -> tuple[dict, dict]:
    """Produce validated content for one material kind.

    Returns the content as a plain dict and the provenance of the call that made it.
    Raises `UnusableMaterial` when the answer does not validate, so the caller can
    record a failure the teacher can retry rather than storing something broken.
    """
    if kind not in PROMPTS and kind != "ppt":
        raise UnusableMaterial(f"Unknown material kind: {kind}")

    context = build_context(course, planned_class, topics, unit_titles, total_classes)

    if kind == "ppt":
        # The deck is planned in two validated passes by its own planner (format
        # "deck-2"); see app/ai/materials/deck_planner.py. The neighbouring classes
        # are in the context so the recap and closing slides are not invented.
        from app.ai.materials.deck_planner import UnusableDeck, plan_deck
        context += ("\n\nPREVIOUS CLASS\n" + describe_class(previous_class)
                    + "\n\nNEXT CLASS\n" + describe_class(next_class))
        try:
            return plan_deck(context, topics, planned_class.duration_minutes,
                             previous_class is not None)
        except UnusableDeck as exc:
            raise UnusableMaterial(str(exc)) from exc

    template = PROMPTS[kind]
    fields = {"context": context, "duration": planned_class.duration_minutes}

    if kind == "recap":
        if previous_class is not None:
            previous_topics = ", ".join(
                link.syllabus_topic.title
                for link in getattr(previous_class, "topics", [])
                if link.syllabus_topic is not None
            )
            fields["previous_context"] = (
                f"The previous class was class {previous_class.sequence}, "
                f'"{previous_class.title}"'
                + (f", which covered: {previous_topics}." if previous_topics else ".")
            )
        else:
            fields["previous_context"] = (
                "This is the first class of the course, so there is no previous class."
            )

    prompt = template.format(**fields)

    with record_calls() as calls:
        raw = llm_client.generate_content(
            prompt=prompt,
            response_mime_type="application/json",
            max_retries=2,
            request_timeout=TIMEOUTS.get(kind, DEFAULT_TIMEOUT),
            groq_completion_limit=COMPLETION_LIMITS.get(kind, DEFAULT_COMPLETION_LIMIT),
            local_fallback=False,
        )
    # The provider that actually answered, not the one configured first. A teacher
    # reporting a bad deck should not have us guessing which model wrote it.
    succeeded = next((call for call in reversed(calls) if call.get("ok")), None)
    meta = {
        "provider": (succeeded or {}).get("provider"),
        "model": (succeeded or {}).get("model"),
        "prompt_version": PROMPT_VERSION,
        "usage": (succeeded or {}).get("usage"),
    }

    schema = MATERIAL_SCHEMAS[kind]
    try:
        validated = schema.model_validate(raw)
    except ValidationError as exc:
        logger.warning("Generated %s did not validate: %s", kind, exc)
        raise UnusableMaterial(
            f"The generated {kind} did not match the required structure. Retry it."
        ) from exc
    return validated.model_dump(mode="json"), meta
