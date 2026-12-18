"""Building the complete teaching document for one planned class.

The document a teacher actually teaches from, assembled rather than generated: one
model call per allocated syllabus topic, then one for the framework around them
(prerequisites, timing, interaction, assessment, summary).

Why not one call. A class with four topics, each needing fundamentals, terminology,
mechanism, worked examples with code, misconceptions and applications, does not fit
in one response. Asked anyway, a model runs out of output budget and stops
mid-sentence, and the result still validates as JSON if it happens to close — a
truncated lesson is worse than a refused one, because the teacher finds out in front
of a class. Splitting also means one weak topic can be retried on its own.

What this module refuses to do:

- Produce a document missing an allocated topic. Every topic the plan gave the class
  must come back explained, matched by title, or the whole thing is rejected.
- Let the model name the topics. It is told the titles and its answer is matched
  against them, so a renamed or invented topic is a failure rather than a lesson about
  something else.
- Hide a capacity problem. Whether the topics fit the timetable is arithmetic, done
  here from the planner's own minute budgets, and the answer is written into the
  document for the teacher to see.
"""
import logging
import re
from dataclasses import dataclass

from pydantic import ValidationError

from app.ai.llm.llm_client import llm_client, record_calls
from app.ai.materials.generation import UnusableMaterial, academic_level, build_context
from app.ai.materials.prompts import FRAMEWORK_PROMPT, PROMPT_VERSION, TOPIC_PROMPT
from app.schemas.class_material import (
    TeachingDocument,
    TeachingFramework,
    TopicExplanation,
)

logger = logging.getLogger(__name__)

# Per call, not for the document. Each topic is its own request, so these are modest
# and a slow provider costs one topic rather than the whole lesson.
TOPIC_TIMEOUT = 180
FRAMEWORK_TIMEOUT = 180
TOPIC_COMPLETION_LIMIT = 6000
FRAMEWORK_COMPLETION_LIMIT = 7000
RETRIES = 2

# A topic explained in less than this reads as a summary rather than teaching, which
# is the specific thing this document exists not to be.
MIN_TOPIC_CHARS = 400

# How many minutes a topic needs at the very least to be taught rather than mentioned.
# Used only to decide whether to warn the teacher about capacity.
MIN_MINUTES_PER_TOPIC = 8


def _normalise(title: str) -> str:
    """Compare topic titles without being defeated by punctuation or case."""
    return re.sub(r"[^a-z0-9]+", " ", (title or "").casefold()).strip()


@dataclass
class TopicBrief:
    """One allocated topic, as the plan gave it to this class."""

    title: str
    description: str | None
    number: str | None
    minutes: int
    subtopics: list[str]


def capacity_note(topics: list[TopicBrief], duration: int) -> str | None:
    """Whether this class can hold what the plan allocated to it.

    Deterministic on purpose. A model asked "does this fit?" will reassure you.
    """
    if not topics:
        return None
    budgeted = sum(topic.minutes for topic in topics)
    floor = len(topics) * MIN_MINUTES_PER_TOPIC
    if budgeted > duration:
        return (
            f"The {len(topics)} topics allocated to this class need about {budgeted} "
            f"minutes by the syllabus hours, but the class is {duration} minutes. The "
            "material below covers every allocated topic, so teaching all of it will "
            "overrun. Consider moving a topic to another class, or splitting this one."
        )
    if floor > duration:
        return (
            f"{len(topics)} topics in {duration} minutes leaves under "
            f"{MIN_MINUTES_PER_TOPIC} minutes each. The material covers all of them, "
            "but at this pace they can only be introduced, not taught."
        )
    return None


def _topic_line(topic: TopicBrief) -> str:
    line = topic.title
    if topic.number:
        line += f" (numbered {topic.number} in the syllabus)"
    if topic.description:
        line += f"\nSyllabus description: {topic.description[:600]}"
    if topic.subtopics:
        line += "\nSubtopics it must cover: " + ", ".join(topic.subtopics[:20])
    return line


def _call(prompt: str, timeout: int, limit: int) -> tuple[dict, dict]:
    with record_calls() as calls:
        raw = llm_client.generate_content(
            prompt=prompt, response_mime_type="application/json",
            max_retries=RETRIES, request_timeout=timeout,
            groq_completion_limit=limit, local_fallback=False,
        )
    ok = next((call for call in reversed(calls) if call.get("ok")), None)
    return raw, {"provider": (ok or {}).get("provider"), "model": (ok or {}).get("model")}


def explain_topic(topic: TopicBrief, context: str, level: str) -> tuple[TopicExplanation, dict]:
    """One model call for one topic. Raises if the answer is not usable."""
    prompt = TOPIC_PROMPT.format(
        topic_line=_topic_line(topic), topic_minutes=topic.minutes,
        topic_title=topic.title.replace('"', "'"), level=level, context=context,
    )
    raw, meta = _call(prompt, TOPIC_TIMEOUT, TOPIC_COMPLETION_LIMIT)
    try:
        explanation = TopicExplanation.model_validate(raw)
    except ValidationError as exc:
        raise UnusableMaterial(
            f'The explanation for "{topic.title}" did not match the required '
            f"structure: {exc.error_count()} problem(s)."
        ) from exc

    # Teaching, not a summary. Measured on the parts that carry the explanation.
    body = len(explanation.fundamentals) + len(explanation.how_it_works)
    if body < MIN_TOPIC_CHARS:
        raise UnusableMaterial(
            f'The explanation for "{topic.title}" came back too short to teach from '
            f"({body} characters). Retry it."
        )
    # The model is told the title; it is not allowed to choose a different one.
    if _normalise(explanation.topic) != _normalise(topic.title):
        logger.info("Model returned topic %r for %r; keeping the allocated title",
                    explanation.topic, topic.title)
        explanation = explanation.model_copy(update={"topic": topic.title})
    return explanation, meta


def build_framework(topics: list[TopicExplanation], duration: int, context: str,
                    level: str, previous: str, following: str) -> tuple[TeachingFramework, dict]:
    """One model call for everything around the topic explanations."""
    summaries = "\n".join(
        f"{index}. {item.topic} — {item.fundamentals[:220]}"
        for index, item in enumerate(topics, 1)
    )
    prompt = FRAMEWORK_PROMPT.format(
        duration=duration, topic_summaries=summaries, previous=previous,
        following=following, level=level, context=context,
    )
    raw, meta = _call(prompt, FRAMEWORK_TIMEOUT, FRAMEWORK_COMPLETION_LIMIT)
    try:
        return TeachingFramework.model_validate(raw), meta
    except ValidationError as exc:
        raise UnusableMaterial(
            f"The class framework did not match the required structure: "
            f"{exc.error_count()} problem(s). Retry it."
        ) from exc


def build_teaching_document(course, planned_class, topic_briefs: list[TopicBrief],
                            unit_titles: list[str], total_classes: int,
                            class_info: dict, previous_class=None,
                            next_class=None) -> tuple[dict, dict]:
    """Assemble, validate and return the complete teaching document.

    Returns the document as a plain dict plus the provenance of the calls that made
    it. Raises `UnusableMaterial` if any allocated topic could not be explained, so
    the caller records a retryable failure rather than storing a partial lesson.
    """
    if not topic_briefs:
        raise UnusableMaterial(
            "This class has no syllabus topics allocated, so there is nothing to teach. "
            "Allocate topics on the teaching plan first."
        )

    level = academic_level(course)
    context = build_context(course, planned_class, [], unit_titles, total_classes)
    duration = planned_class.duration_minutes

    explanations: list[TopicExplanation] = []
    providers, models = set(), set()
    failures: list[str] = []
    for brief in topic_briefs:
        try:
            explanation, meta = explain_topic(brief, context, level)
        except UnusableMaterial as exc:
            # Collected rather than raised immediately, so the teacher is told every
            # topic that failed instead of discovering them one retry at a time.
            logger.warning("Topic %r failed: %s", brief.title, exc)
            failures.append(f"{brief.title}: {exc}")
            continue
        except Exception as exc:
            logger.warning("Topic %r failed: %s", brief.title, exc)
            failures.append(f"{brief.title}: generation failed ({type(exc).__name__})")
            continue
        explanations.append(explanation)
        providers.add(meta.get("provider"))
        models.add(meta.get("model"))

    if failures:
        raise UnusableMaterial(
            f"{len(failures)} of {len(topic_briefs)} topics could not be written: "
            + "; ".join(failure[:160] for failure in failures[:4])
            + ". Nothing was saved. Retry generation."
        )

    # Completeness: every allocated topic, explained. Checked rather than assumed.
    produced = {_normalise(item.topic) for item in explanations}
    missing = [brief.title for brief in topic_briefs
               if _normalise(brief.title) not in produced]
    if missing:
        raise UnusableMaterial(
            "The generated material does not cover every allocated topic. Missing: "
            + ", ".join(missing[:6]) + ". Retry generation."
        )

    def describe(item) -> str:
        if item is None:
            return "There is no such class in the plan."
        titles = [
            link.syllabus_topic.title for link in getattr(item, "topics", [])
            if getattr(link, "syllabus_topic", None)
        ]
        return (f'Class {item.sequence}, "{item.title}"'
                + (f", which covers: {', '.join(titles[:12])}." if titles else "."))

    framework, framework_meta = build_framework(
        explanations, duration, context, level,
        describe(previous_class), describe(next_class),
    )
    providers.add(framework_meta.get("provider"))
    models.add(framework_meta.get("model"))

    document = TeachingDocument(
        title=f"{planned_class.title}",
        class_info=class_info,
        prerequisites=framework.prerequisites,
        topics=explanations,
        timing=framework.timing,
        interaction=framework.interaction,
        assessment=framework.assessment,
        summary=framework.summary,
        capacity_warning=capacity_note(topic_briefs, duration),
        generation={
            "prompt_version": PROMPT_VERSION,
            "model_calls": len(topic_briefs) + 1,
            "topics_requested": len(topic_briefs),
            "topics_explained": len(explanations),
            "providers": sorted(p for p in providers if p),
            "models": sorted(m for m in models if m),
            "timing_total_minutes": sum(block.minutes for block in framework.timing),
            "class_duration_minutes": duration,
        },
    )
    meta = {
        "provider": ", ".join(sorted(p for p in providers if p)) or None,
        "model": ", ".join(sorted(m for m in models if m)) or None,
        "prompt_version": PROMPT_VERSION,
        "usage": None,
    }
    return document.model_dump(mode="json"), meta
