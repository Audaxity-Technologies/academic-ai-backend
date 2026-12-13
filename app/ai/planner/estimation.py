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
    # A revision or assessment class may cover a whole unit or the whole course; a
    # final revision of a 96-topic syllabus used to fail validation here and throw
    # the model's entire plan away.
    topics: list[int] = Field(default_factory=list, max_length=2000)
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
    current_unit = budgets[0].unit_id if budgets else None
    # Where in `classes` the current unit started, so "did this unit take three or
    # more sessions?" is counted rather than estimated.
    unit_started_at = 0
    # Consecutive topics shorter than a class, waiting to be shared into sessions.
    run: list[int] = []

    def add_session(indices: list[int], unit_title: str) -> None:
        titles = [budgets[index - 1].title for index in indices]
        title = titles[0] if len(titles) == 1 else f"{unit_title}: {titles[0]} to {titles[-1]}"
        classes.append(ClassDraft(
            title=title[:255],
            kind="lecture",
            topics=list(indices),
            objectives=[f"Explain {item}" for item in titles[:3]],
            teaching_notes=None,
        ))

    def flush(unit_title: str) -> None:
        """Share the waiting topics across as many sessions as their minutes need.

        Packing greedily ("fill a class, then start the next") wasted the remainder
        of most classes: a 4-hour unit of 13 topics is 18.5 minutes a topic, so
        only two fit a 50-minute class and the unit took 7 classes instead of 5.
        The number of sessions now comes from the minutes, and the topics are
        divided between them in order, each going to the session its midpoint
        falls in.
        """
        nonlocal run
        if not run:
            return
        minutes = [budgets[index - 1].minutes for index in run]
        total = sum(minutes)
        sessions = max(1, math.ceil(round(total / slot_minutes, 6)))
        share = total / sessions
        groups: list[list[int]] = [[] for _ in range(sessions)]
        elapsed = 0.0
        for index, topic_minutes in zip(run, minutes):
            middle = elapsed + topic_minutes / 2
            groups[min(sessions - 1, int(middle // share))].append(index)
            elapsed += topic_minutes
        for group in groups:
            if group:
                add_session(group, unit_title)
        run = []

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
        run.append(index)

    close_unit(current_unit)
    if not classes:
        classes.append(ClassDraft(title="Course introduction", kind="lecture",
                                  topics=list(range(1, len(budgets) + 1)) or []))
    return PlanDraft(classes=classes, notes=[
        "This plan was grouped in syllabus order without a teaching model, so the "
        "pairing of topics is mechanical. Review the grouping before approving it."
    ])


def fit_to_hours(draft: PlanDraft, budgets: list[TopicBudget],
                 slot_minutes: int) -> tuple[PlanDraft, int]:
    """Give each of the model's teaching sessions the number of classes its topics need.

    The model is good at grouping and ordering topics and poor at counting: asked
    for 54 sessions for a 45-hour syllabus it returned 26, and said so in its own
    notes. A plan like that would end the syllabus weeks early or cram two hours
    into one class. Durations come from the syllabus, not the model, so every
    lecture group is split into as many consecutive classes as its minutes need
    (a topic listed in several groups counts a share in each), keeping the model's
    grouping, order, objectives and notes. Revision and assessment sessions are
    left as they are. Returns the fitted draft and how many classes were added.
    """
    appearances: dict[int, int] = {}
    for item in draft.classes:
        if item.kind == "lecture":
            for index in set(item.topics):
                appearances[index] = appearances.get(index, 0) + 1

    # How many classes each lecture group needs, decided for all of them at once.
    #
    # Rounding each group on its own was wrong by exactly the amount the
    # rounding adds up to: on a 45-hour syllabus it produced 48 lecture classes
    # — 2880 minutes against the 2700 the syllabus prints — while the plan said
    # in its own first line that every duration came from the printed hours.
    # Three phantom hours is three classes a teacher is told to find.
    #
    # So the budget is shared out by largest remainder: every group gets the
    # whole classes its minutes pay for, and the classes left over go to the
    # groups with the largest fraction unspent. The total is then the budget,
    # not the budget plus whatever rounding happened to collect.
    wanted = _sessions_per_group(draft, budgets, appearances, slot_minutes)

    fitted: list[ClassDraft] = []
    added = 0
    for position, item in enumerate(draft.classes):
        topics = [index for index in item.topics if 1 <= index <= len(budgets)]
        if item.kind != "lecture" or not topics:
            fitted.append(item)
            continue
        minutes = [budgets[index - 1].minutes / appearances.get(index, 1) for index in topics]
        total = sum(minutes)
        sessions = wanted.get(position, 1)
        if sessions == 1:
            fitted.append(item)
            continue
        share = total / sessions
        parts: list[list[int]] = [[] for _ in range(sessions)]
        start = 0.0
        for index, topic_minutes in zip(topics, minutes):
            end = start + topic_minutes
            if topic_minutes > share:
                # Longer than a class: taught across every class it overlaps.
                for part in range(sessions):
                    if start < (part + 1) * share - 1e-6 and end > part * share + 1e-6:
                        parts[part].append(index)
            else:
                middle = (start + end) / 2
                parts[min(sessions - 1, int(middle // share))].append(index)
            start = end
        parts = [part for part in parts if part]
        for number, part in enumerate(parts, 1):
            suffix = f" (part {number} of {len(parts)})" if len(parts) > 1 else ""
            fitted.append(item.model_copy(update={
                "title": f"{item.title}{suffix}"[:255], "topics": part}))
        added += len(parts) - 1
    return draft.model_copy(update={"classes": fitted}), added


def _sessions_per_group(draft, budgets: list[TopicBudget],
                        appearances: dict[int, int],
                        slot_minutes: int) -> dict[int, int]:
    """Share the printed hours out across the model's lecture groups.

    Returns `{position in draft.classes: number of classes}` for lecture groups
    only. Every group gets at least one class — a group the model made is a
    group the teacher will teach — and the rest of the budget goes by largest
    remainder, so the classes sum to the hours the syllabus prints.

    When the model returns more groups than the budget has classes, each still
    gets its one and the total exceeds the budget. That is a real overshoot
    rather than a rounding artefact, and `propose_plan` says so.
    """
    shares: dict[int, float] = {}
    for position, item in enumerate(draft.classes):
        if item.kind != "lecture":
            continue
        topics = [index for index in item.topics if 1 <= index <= len(budgets)]
        if not topics:
            continue
        shares[position] = sum(
            budgets[index - 1].minutes / appearances.get(index, 1)
            for index in topics)

    if not shares:
        return {}

    # The same definition `propose_plan` uses for the whole budget: whole class
    # slots are the only unit a timetable has, so the hours are rounded up to
    # the slots that hold them.
    budget = max(len(shares), math.ceil(sum(shares.values()) / slot_minutes))

    # Hamilton's method. Each group takes the whole classes its minutes pay
    # for, then the classes still unallocated go to the groups with the largest
    # unpaid fraction, so the total is the budget exactly.
    counts = {position: max(1, int(minutes // slot_minutes))
              for position, minutes in shares.items()}
    left = budget - sum(counts.values())
    if left > 0:
        order = sorted(
            shares,
            # Largest unpaid fraction first; ties go to the earlier group, so
            # the extra class lands at the start of the course rather than
            # wherever the sort happened to put it.
            key=lambda position: (
                shares[position] - counts[position] * slot_minutes, -position),
            reverse=True)
        index = 0
        while left > 0 and order:
            counts[order[index % len(order)]] += 1
            index += 1
            left -= 1
    elif left < 0:
        # More groups than classes: every group still gets its one, and the
        # overshoot is real rather than a rounding artefact.
        pass
    return counts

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
            draft, added = fit_to_hours(draft, budgets, slot_minutes)
            if added:
                assumptions.append(
                    f"The teaching model grouped the topics into fewer sessions than "
                    f"the printed hours need, so {added} of its sessions were split to "
                    "match them. Split sessions are marked \"part 1 of 2\" and so on."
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
