"""Estimating how many classes a syllabus needs, and what to teach in each.

The engine is deliberately in four separable parts, because only one of them should
ever be a model's opinion:

1. Budget (arithmetic). How many minutes each topic needs. Official hours printed in
   the syllabus are used when present. When they are absent the minutes are estimated
   from the topic's shape, and every estimate is labelled as one.
2. Capacity (arithmetic). How many sessions the term calendar actually allows, from
   the course start date, end date and weekly cadence.
3. Allocation (model, with a deterministic fallback). Which topics are taught
   together, in what order, with what objectives, and where revision and assessment
   belong. This is judgement, so it is the part the model does. If the model fails,
   times out or returns something that does not validate, a deterministic allocator
   produces a usable plan instead and the plan records that it did.
4. Scheduling (arithmetic). Which date each session falls on, given the cadence and
   the holidays the teacher listed.

Nothing here writes to the database. It returns a proposal; `teaching_plan_service`
decides whether to persist it, and a teacher decides whether it becomes the schedule.
"""
import logging
import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.ai.llm.llm_client import llm_client
from app.ai.planner.prompts import PLAN_PROMPT, PROMPT_VERSION

logger = logging.getLogger(__name__)

# What a topic costs when the syllabus does not say. A topic is a teaching unit of
# roughly twenty minutes of exposition; each subtopic adds a few minutes more. These
# are starting points for a teacher to correct, not claims about any real course, and
# every duration derived from them is reported as an estimate.
DEFAULT_TOPIC_MINUTES = 20
DEFAULT_SUBTOPIC_MINUTES = 8
MIN_TOPIC_MINUTES = 10
# Twenty hours for a single topic is already implausible, but the bound exists to
# contain a misparsed figure ("8-10" read as 810), not to second-guess a syllabus.
# Clamping lower than this silently shrank units that legitimately state 9 or 12
# hours, which made the plan disagree with the document it came from.
MAX_TOPIC_MINUTES = 1200

# One attempt, bounded: a teacher is waiting, and the fallback allocator is good
# enough that stalling for a slow provider is the worse trade.
PLAN_RETRIES = 1
PLAN_TIMEOUT = 90

# The weekly pattern a course meets on, by how many sessions it has per week. Indian
# college timetables are overwhelmingly fixed weekly slots, so spacing sessions across
# the week rather than stacking them is the realistic default. 0 = Monday.
WEEKDAY_PATTERNS = {
    1: (0,),
    2: (0, 3),
    3: (0, 2, 4),
    4: (0, 1, 3, 4),
    5: (0, 1, 2, 3, 4),
    6: (0, 1, 2, 3, 4, 5),
}


@dataclass
class TopicBudget:
    """One schedulable topic: a top-level syllabus topic and everything under it."""

    topic_id: UUID
    title: str
    unit_id: UUID | None
    unit_title: str
    number: str | None
    subtopics: int
    minutes: int
    # Where the minutes came from. "official" means the syllabus printed hours for
    # this topic or its unit; "estimated" means this engine guessed.
    source: Literal["official", "estimated"]


@dataclass
class ClassProposal:
    title: str
    kind: str
    topics: list[TopicBudget]
    objectives: list[str] = field(default_factory=list)
    teaching_notes: str | None = None
    duration_minutes: int = 60
    scheduled_on: date | None = None


@dataclass
class PlanProposal:
    classes: list[ClassProposal]
    assumptions: list[str]
    basis: dict


class ClassDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=255)
    kind: Literal["lecture", "revision", "assessment"]
    topics: list[int] = Field(default_factory=list, max_length=60)
    objectives: list[str] = Field(default_factory=list, max_length=8)
    teaching_notes: str | None = Field(default=None, max_length=2000)


class PlanDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    classes: list[ClassDraft] = Field(max_length=400)
    topics_needing_extra_time: list[int] = Field(default_factory=list, max_length=200)
    notes: list[str] = Field(default_factory=list, max_length=20)


class UnusablePlan(ValueError):
    """The model answered about topics it was not given, or left some unplanned."""


def build_budgets(topics, units_by_id) -> list[TopicBudget]:
    """Turn confirmed syllabus topics into schedulable units with minute budgets.

    Only top-level topics are scheduled. A subtopic is taught inside its parent's
    session, so scheduling both would double-count the syllabus and produce a plan
    with twice as many classes as the course has. Subtopics still count towards their
    parent's budget, and syllabus coverage is still measured over every topic.
    """
    children: dict[UUID, int] = {}
    for topic in topics:
        if topic.parent_id is not None:
            children[topic.parent_id] = children.get(topic.parent_id, 0) + 1

    top_level = [topic for topic in topics if topic.parent_id is None]

    # A unit's official hours are shared out across its own topics, weighted by how
    # much each one contains, so a unit stating "9 hours" does not give every topic
    # nine hours.
    unit_weights: dict[UUID | None, int] = {}
    for topic in top_level:
        weight = 1 + children.get(topic.id, 0)
        unit_weights[topic.syllabus_unit_id] = unit_weights.get(
            topic.syllabus_unit_id, 0
        ) + weight

    budgets = []
    for topic in top_level:
        subtopics = children.get(topic.id, 0)
        unit = units_by_id.get(topic.syllabus_unit_id)
        unit_hours = getattr(unit, "official_hours", None) if unit else None

        if topic.official_hours:
            minutes, source = round(topic.official_hours * 60), "official"
        elif unit_hours:
            weight = 1 + subtopics
            total_weight = unit_weights.get(topic.syllabus_unit_id) or weight
            minutes = round(unit_hours * 60 * weight / total_weight)
            source = "official"
        else:
            minutes = DEFAULT_TOPIC_MINUTES + subtopics * DEFAULT_SUBTOPIC_MINUTES
            source = "estimated"

        budgets.append(TopicBudget(
            topic_id=topic.id,
            title=topic.title,
            unit_id=topic.syllabus_unit_id,
            unit_title=(unit.title if unit else "Syllabus topics"),
            number=topic.number,
            subtopics=subtopics,
            minutes=max(MIN_TOPIC_MINUTES, min(MAX_TOPIC_MINUTES, minutes)),
            source=source,
        ))
    return budgets


def session_dates(start: date | None, end: date | None, per_week: int,
                  holidays: set[date], count: int) -> list[date | None]:
    """The dates the first `count` sessions fall on, skipping holidays.

    Returns None for any session that does not fit before the course end date, rather
    than inventing dates past the end of term. The caller reports that as a capacity
    problem for the teacher to resolve.
    """
    if start is None or per_week < 1:
        return [None] * count
    pattern = WEEKDAY_PATTERNS.get(min(per_week, 6), WEEKDAY_PATTERNS[5])
    # More than six sessions a week means more than one session on some days; repeat
    # the weekday pattern to express that rather than refusing to plan.
    repeats = max(1, math.ceil(per_week / len(pattern)))

    dates: list[date] = []
    cursor = start
    # A generous but finite walk: three years of term is far beyond any real course
    # and stops a bad cadence from looping forever.
    limit = start + timedelta(days=3 * 365)
    while len(dates) < count and cursor <= limit:
        if (end is not None and cursor > end) and dates:
            break
        if cursor.weekday() in pattern and cursor not in holidays:
            for _ in range(repeats):
                if len(dates) < count and (end is None or cursor <= end):
                    dates.append(cursor)
        cursor += timedelta(days=1)
    return [*dates, *[None] * (count - len(dates))]


def calendar_capacity(start: date | None, end: date | None, per_week: int,
                      holidays: set[date]) -> int | None:
    """How many sessions the term actually has room for, or None if it is open-ended."""
    if start is None or end is None or per_week < 1:
        return None
    weeks = ((end - start).days / 7) + 1
    nominal = int(weeks * per_week)
    if nominal <= 0:
        return 0
    lost = sum(1 for day in holidays if start <= day <= end)
    return max(0, nominal - lost)


def _topic_lines(budgets: list[TopicBudget]) -> str:
    lines = []
    for index, topic in enumerate(budgets, 1):
        detail = f"{index}. [{topic.unit_title}] {topic.title}"
        if topic.number:
            detail += f" (numbered {topic.number})"
        if topic.subtopics:
            detail += f", {topic.subtopics} subtopic" + ("" if topic.subtopics == 1 else "s")
        detail += f", about {topic.minutes} min"
        detail += " from the syllabus" if topic.source == "official" else " (estimated)"
        lines.append(detail)
    return "\n".join(lines)


def _course_context(course) -> str:
    parts = []
    if course.code:
        parts.append(f"Code: {course.code}")
    if course.semester:
        parts.append(f"Term: {course.semester}")
    if course.department:
        parts.append(f"Department: {course.department}")
    if course.description:
        parts.append(f"Description: {course.description[:500]}")
    return "\n".join(parts)


def allocate_with_model(course, budgets: list[TopicBudget], lecture_slots: int,
                        slot_minutes: int, support_slots: int) -> tuple[PlanDraft, dict]:
    """Ask the model to group the topics. Raises if the answer is not usable."""
    prompt = PLAN_PROMPT.format(
        lecture_slots=lecture_slots,
        slot_minutes=slot_minutes,
        support_slots=support_slots,
        topic_count=len(budgets),
        course_name=course.name,
        course_context=_course_context(course),
        topics=_topic_lines(budgets),
    )
    raw = llm_client.generate_content(
        prompt=prompt,
        response_mime_type="application/json",
        max_retries=PLAN_RETRIES,
        request_timeout=PLAN_TIMEOUT,
        groq_completion_limit=8000,
    )
    try:
        draft = PlanDraft.model_validate(raw)
    except ValidationError as exc:
        raise UnusablePlan(f"The planner returned an unusable structure: {exc}") from exc

    allocated = {index for item in draft.classes for index in item.topics}
    expected = set(range(1, len(budgets) + 1))
    if unknown := allocated - expected:
        raise UnusablePlan(f"The planner referred to topics that do not exist: {sorted(unknown)}")
    if missing := expected - allocated:
        raise UnusablePlan(f"{len(missing)} syllabus topics were left unplanned")
    if not any(item.kind == "lecture" for item in draft.classes):
        raise UnusablePlan("The planner produced no teaching sessions")
    return draft, {"provider": None, "model": None}


def allocate_deterministically(budgets: list[TopicBudget], slot_minutes: int) -> PlanDraft:
    """Pack topics into sessions in syllabus order, without asking a model.

    Used when the model is unavailable or its answer does not validate. It makes no
    teaching judgement at all: it keeps syllabus order, fills each session up to the
    class length, never splits a unit across a session boundary unnecessarily, and
    adds a revision session after any unit that took three or more sessions.
    """
    classes: list[ClassDraft] = []
    current: list[int] = []
    current_minutes = 0
    current_unit = budgets[0].unit_id if budgets else None
    # Where in `classes` the current unit started, so "did this unit take three or
    # more sessions?" is counted rather than estimated.
    unit_started_at = 0

    def flush(unit_title: str) -> None:
        nonlocal current, current_minutes
        if not current:
            return
        titles = [budgets[index - 1].title for index in current]
        title = titles[0] if len(titles) == 1 else f"{unit_title}: {titles[0]} to {titles[-1]}"
        classes.append(ClassDraft(
            title=title[:255],
            kind="lecture",
            topics=list(current),
            objectives=[f"Explain {item}" for item in titles[:3]],
            teaching_notes=None,
        ))
        current, current_minutes = [], 0

    def close_unit(unit_id) -> None:
        """Add a revision session for a unit that took three or more sessions."""
        nonlocal unit_started_at
        flush(_unit_title(budgets, unit_id))
        if len(classes) - unit_started_at >= 3:
            classes.append(ClassDraft(
                title=f"Revision: {_unit_title(budgets, unit_id)}"[:255],
                kind="revision",
                topics=[i for i, item in enumerate(budgets, 1)
                        if item.unit_id == unit_id],
                objectives=["Consolidate the unit before moving on"],
            ))
        unit_started_at = len(classes)

    for index, topic in enumerate(budgets, 1):
        if topic.unit_id != current_unit:
            close_unit(current_unit)
            current_unit = topic.unit_id

        # A topic longer than a single class gets its own sessions rather than being
        # crammed in beside others.
        if topic.minutes >= slot_minutes:
            flush(topic.unit_title)
            sessions = max(1, math.ceil(topic.minutes / slot_minutes))
            for part in range(sessions):
                suffix = f" (part {part + 1} of {sessions})" if sessions > 1 else ""
                classes.append(ClassDraft(
                    title=f"{topic.title}{suffix}"[:255],
                    kind="lecture",
                    topics=[index],
                    objectives=[f"Explain {topic.title}"],
                ))
            continue

        if current and current_minutes + topic.minutes > slot_minutes:
            flush(topic.unit_title)
        current.append(index)
        current_minutes += topic.minutes

    close_unit(current_unit)
    if not classes:
        classes.append(ClassDraft(title="Course introduction", kind="lecture",
                                  topics=list(range(1, len(budgets) + 1)) or []))
    return PlanDraft(classes=classes, notes=[
        "This plan was grouped in syllabus order without a teaching model, so the "
        "pairing of topics is mechanical. Review the grouping before approving it."
    ])


def _unit_title(budgets: list[TopicBudget], unit_id) -> str:
    for topic in budgets:
        if topic.unit_id == unit_id:
            return topic.unit_title
    return "Syllabus topics"


def propose_plan(course, topics, units, holidays: set[date] | None = None,
                 use_model: bool = True) -> PlanProposal:
    """Produce a complete class-by-class proposal for a course.

    `topics` are the confirmed syllabus topics of the active version, `units` their
    units. Returns a proposal with every duration and date filled in, plus the
    assumptions a teacher needs to read before approving it.
    """
    holidays = holidays or set()
    units_by_id = {unit.id: unit for unit in units}
    budgets = build_budgets(topics, units_by_id)
    if not budgets:
        raise ValueError("The confirmed syllabus has no teachable topics to plan.")

    slot_minutes = course.class_duration_minutes or 60
    per_week = course.classes_per_week or 0
    total_minutes = sum(topic.minutes for topic in budgets)
    lecture_slots = max(1, math.ceil(total_minutes / slot_minutes))
    support_slots = max(1, round(lecture_slots * 0.2))
    official = sum(1 for topic in budgets if topic.source == "official")

    assumptions: list[str] = []
    if official == 0:
        assumptions.append(
            "The syllabus did not state teaching hours, so every duration in this plan "
            f"is an estimate: {DEFAULT_TOPIC_MINUTES} minutes per topic plus "
            f"{DEFAULT_SUBTOPIC_MINUTES} minutes per subtopic."
        )
    elif official < len(budgets):
        assumptions.append(
            f"The syllabus stated hours for {official} of {len(budgets)} topics. "
            "The rest are estimated from the number of subtopics."
        )
    else:
        assumptions.append("Every duration here comes from the hours printed in the syllabus.")

    source = "ai"
    draft: PlanDraft | None = None
    if use_model:
        try:
            draft, _ = allocate_with_model(
                course, budgets, lecture_slots, slot_minutes, support_slots
            )
        except Exception as exc:
            # Any provider failure, timeout or unusable answer falls through to the
            # deterministic allocator. A teacher gets a plan they can edit rather than
            # an error, and the plan says it was not model-allocated.
            logger.warning("Model allocation unusable for course %s: %s", course.id, exc)
            draft = None
    if draft is None:
        draft = allocate_deterministically(budgets, slot_minutes)
        source = "deterministic"
        if use_model:
            # The teacher asked for the model; say it failed rather than let the
            # plan read as though grouping in syllabus order was their choice.
            assumptions.append(
                "The teaching model could not be reached or gave an unusable answer, "
                "so this plan fell back to syllabus order. Propose a new plan later to "
                "have the model group the topics."
            )

    classes: list[ClassProposal] = []
    for item in draft.classes:
        selected = [budgets[index - 1] for index in item.topics
                    if 1 <= index <= len(budgets)]
        classes.append(ClassProposal(
            title=item.title,
            kind=item.kind,
            topics=selected,
            objectives=[text[:500] for text in item.objectives],
            teaching_notes=item.teaching_notes,
            duration_minutes=slot_minutes,
        ))

    dates = session_dates(course.start_date, course.end_date, per_week, holidays,
                          len(classes))
    for proposal, day in zip(classes, dates, strict=True):
        proposal.scheduled_on = day

    capacity = calendar_capacity(course.start_date, course.end_date, per_week, holidays)
    if capacity is not None and len(classes) > capacity:
        assumptions.append(
            f"This syllabus needs about {len(classes)} sessions but the term dates and "
            f"a cadence of {per_week} class{'' if per_week == 1 else 'es'} a week allow "
            f"about {capacity}. The last {len(classes) - capacity} session"
            f"{'' if len(classes) - capacity == 1 else 's'} have no date. Extend the "
            "term, add a class each week, or reduce what is taught."
        )
    if course.start_date is None:
        assumptions.append(
            "The course has no start date, so no session has been given a date. Add "
            "term dates to schedule the plan."
        )
    if draft.topics_needing_extra_time:
        flagged = [budgets[index - 1].title for index in draft.topics_needing_extra_time
                   if 1 <= index <= len(budgets)]
        if flagged:
            assumptions.append(
                "Flagged as likely to need more time than budgeted: "
                + "; ".join(flagged[:10]) + "."
            )
    # The model's notes are its own commentary. Its counts are not checked (one
    # said "45 lecture sessions ... total 50" about a plan of 36), so they are
    # marked as the model's and never read as the planner's own statements. The
    # fallback allocator's notes are the system's and stay unmarked.
    prefix = "Teaching model's note: " if source == "ai" else ""
    assumptions.extend(f"{prefix}{note[:500]}" for note in draft.notes)

    return PlanProposal(
        classes=classes,
        assumptions=assumptions,
        basis={
            "prompt_version": PROMPT_VERSION,
            "allocation": source,
            "official_hours_topics": official,
            "estimated_hours_topics": len(budgets) - official,
            "total_topics": len(budgets),
            "total_minutes": total_minutes,
            "slot_minutes": slot_minutes,
            "classes_per_week": per_week,
            "lecture_slots_budgeted": lecture_slots,
            "calendar_capacity": capacity,
            "holidays": sorted(day.isoformat() for day in holidays),
            "default_topic_minutes": DEFAULT_TOPIC_MINUTES,
            "default_subtopic_minutes": DEFAULT_SUBTOPIC_MINUTES,
        },
    )
