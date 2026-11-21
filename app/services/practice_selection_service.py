"""Choosing what to practise, and how hard to make it.

The old practice set asked the student to name topics and pick one difficulty for the
whole set. That is still here, unchanged, as the `topics` mode. The other modes choose
topics from facts already recorded — the syllabus, the student's mastery rows, the review
schedule — and adaptive difficulty chooses per topic from the same place.

Every choice is explainable. A topic arrives with the reason it was chosen and, when
difficulty is adaptive, the evidence that set it. Nothing here asserts that a topic is
hard or important: those are not in the data. It only says what the student has done.

Topic selection never reads lecture coverage as evidence of understanding. Coverage tells
us whether a topic has been taught, which is why a topic that was taught but never
assessed is a *reasonable first thing to practise* — and that is the only way it is used.
"""
import logging
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.ai.syllabus.alignment import topic_scope
from app.models.syllabus import SyllabusTopic
from app.models.topic_mastery import (
    DEVELOPING, INSUFFICIENT_EVIDENCE, LEARNING, NOT_ASSESSED, PROFICIENT, STRONG,
    TopicMastery,
)
from app.services.course_service import CourseService
from app.services.practice_grading import DIFFICULTIES, SINGLE_CHOICE
from app.services.syllabus_alignment_service import active_version
from app.services.topic_mastery_service import (
    MasteryThresholds, mastery_rows, review_state,
)

logger = logging.getLogger(__name__)

MAX_TOPICS = 12
TAUGHT_STATUSES = frozenset({"covered", "partially_covered"})

# Where a topic's mastery puts the difficulty of its next question. A student with no
# evidence starts easy, because a hard first question measures nothing fairly.
ADAPTIVE_BY_CATEGORY = {
    NOT_ASSESSED: "easy",
    INSUFFICIENT_EVIDENCE: "easy",
    LEARNING: "easy",
    DEVELOPING: "medium",
    PROFICIENT: "medium",
    STRONG: "hard",
}


def course_topics(db, user, course_id: UUID, document_id):
    CourseService(db).get_course_for_user(course_id, user)
    return list(db.scalars(
        topic_scope(course_id, document_id)
        .options(joinedload(SyllabusTopic.unit))
        .order_by(SyllabusTopic.position, SyllabusTopic.id)))


def adaptive_difficulty(row: TopicMastery | None, thresholds: MasteryThresholds,
                        now) -> tuple[str, str]:
    """The difficulty this topic deserves next, and the evidence for it."""
    if row is None or not row.attempts:
        return "easy", ("You have not answered a question about this topic yet, so this "
                        "starts easy.")
    category = row.category
    difficulty = ADAPTIVE_BY_CATEGORY.get(category, "medium")
    detail = (f"{row.correct} of {row.attempts} answers correct across "
              f"{row.distinct_questions} distinct question"
              f"{'' if row.distinct_questions == 1 else 's'}")
    if category == STRONG:
        reason = f"{detail}, so this steps up to hard."
    elif category == PROFICIENT:
        state = review_state(row, now, thresholds)
        if state["due_for_review"]:
            reason = (f"{detail}. Estimated retention has fallen since then, so this "
                      "stays at medium rather than stepping up.")
        else:
            reason = (f"{detail}, which is solid but thin on distinct questions, so this "
                      "stays at medium.")
    elif category == INSUFFICIENT_EVIDENCE:
        reason = (f"{detail} — not enough yet to judge, so this stays easy and builds "
                  "the evidence.")
    elif category == LEARNING:
        reason = f"{detail}, so this stays easy."
    else:
        reason = f"{detail}, so this stays at medium."
    return difficulty, reason


def resolve_difficulty(requested: str, row, thresholds, now) -> tuple[str, str]:
    if requested != "adaptive":
        return requested, f"You asked for {requested} questions."
    return adaptive_difficulty(row, thresholds, now)


def selection(db, user, course_id: UUID, *, mode: str, topic_ids, unit_id,
              count: int, now) -> tuple[list[dict], list[str]]:
    """The topics a mode would ask about, each with why it was chosen."""
    document_id = active_version(db, course_id)
    topics = course_topics(db, user, course_id, document_id)
    if not topics:
        raise HTTPException(422, "This course has no syllabus topics to practise yet")
    by_id = {topic.id: topic for topic in topics}
    rows = mastery_rows(db, user.id, course_id, document_id)
    thresholds = MasteryThresholds.from_settings()
    notes: list[str] = []

    if mode == "topics":
        chosen = list(dict.fromkeys(topic_ids))
        missing = [topic_id for topic_id in chosen if topic_id not in by_id]
        if missing:
            raise HTTPException(422, "Choose topics from the current course syllabus")
        picked = [(by_id[topic_id], "You chose this topic.") for topic_id in chosen]

    elif mode == "unit":
        within = [topic for topic in topics if topic.syllabus_unit_id == unit_id]
        if not within:
            raise HTTPException(422, "That unit has no topics in the current syllabus")
        unit_name = within[0].unit.title if within[0].unit else "this unit"
        picked = [(topic, f"Part of {unit_name}.") for topic in within[:MAX_TOPICS]]
        if len(within) > MAX_TOPICS:
            notes.append(f"{unit_name} has {len(within)} topics; the first "
                         f"{MAX_TOPICS} by syllabus order are used.")

    elif mode == "weak_topics":
        ranked = weakest(rows, by_id, thresholds, now)
        if not ranked:
            raise HTTPException(
                422,
                "Nothing reads as weak yet. Answer some questions first, or choose "
                "topics yourself.",
            )
        picked = ranked[:MAX_TOPICS]

    elif mode == "mixed":
        picked = mixed(rows, topics, thresholds, now, count)
        notes.append("A spread: what the evidence says is weak, what is due for review, "
                     "and what has not been assessed yet.")

    elif mode == "full_syllabus":
        step = max(1, len(topics) // MAX_TOPICS)
        sampled = topics[::step][:MAX_TOPICS]
        picked = [(topic, "Sampled across the whole syllabus.") for topic in sampled]
        if len(topics) > len(sampled):
            notes.append(f"{len(topics)} topics in the syllabus; {len(sampled)} are "
                         "sampled evenly across it.")
    else:
        raise HTTPException(422, "Unknown practice mode")

    plan = []
    for topic, reason in picked:
        row = rows.get(topic.id)
        plan.append({
            "topic": topic, "reason": reason, "row": row,
            "category": row.category if row else NOT_ASSESSED,
            "estimated_mastery": (round(row.estimated_mastery, 4)
                                  if row and row.attempts else None),
            "confidence": round(row.confidence, 4) if row and row.attempts else None,
        })
    return plan, notes


def weakest(rows, by_id, thresholds, now) -> list[tuple[SyllabusTopic, str]]:
    """Topics the student's own answers show they are struggling with, worst first.

    Only topics with evidence. A topic nobody has assessed is not weak, and practising
    it is a different suggestion with a different reason.
    """
    scored = []
    for topic_id, row in rows.items():
        topic = by_id.get(topic_id)
        if topic is None or not row.attempts:
            continue
        if row.category not in (LEARNING, DEVELOPING, INSUFFICIENT_EVIDENCE):
            state = review_state(row, now, thresholds)
            if not state["due_for_review"]:
                continue
            reason = ("Estimated retention has fallen since you last showed this.")
            scored.append((row.estimated_mastery + 0.5, topic, reason))
            continue
        reason = (f"{row.correct} of {row.attempts} answers correct across "
                  f"{row.distinct_questions} distinct question"
                  f"{'' if row.distinct_questions == 1 else 's'}.")
        scored.append((row.estimated_mastery, topic, reason))
    scored.sort(key=lambda item: (item[0], item[1].position, str(item[1].id)))
    return [(topic, reason) for _, topic, reason in scored]


def mixed(rows, topics, thresholds, now, count) -> list[tuple[SyllabusTopic, str]]:
    """A spread across what the evidence says, in a fixed order of usefulness."""
    by_id = {topic.id: topic for topic in topics}
    picked: list[tuple[SyllabusTopic, str]] = []
    seen: set[UUID] = set()

    def add(items):
        for topic, reason in items:
            if topic.id in seen:
                continue
            seen.add(topic.id)
            picked.append((topic, reason))

    add(weakest(rows, by_id, thresholds, now))
    # Topics with evidence that are holding up, to check they still are.
    add([(by_id[topic_id], "You have shown this before; this checks it has stayed.")
         for topic_id, row in rows.items()
         if topic_id in by_id and row.attempts
         and row.category in (PROFICIENT, STRONG)])
    # Then topics with no evidence at all, which is not weakness but is unmeasured.
    add([(topic, "Not assessed yet, so this establishes a baseline.")
         for topic in topics if topic.id not in rows or not rows[topic.id].attempts])
    limit = min(MAX_TOPICS, max(3, count))
    return picked[:limit]


def practice_plan(db, user, course_id: UUID, body) -> dict:
    """What a mode and difficulty would produce, shown before anything is generated."""
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    thresholds = MasteryThresholds.from_settings()
    plan, notes = selection(db, user, course_id, mode=body.mode,
                            topic_ids=body.topic_ids, unit_id=body.unit_id,
                            count=body.count, now=now)
    kinds = list(dict.fromkeys(body.kinds)) or [SINGLE_CHOICE]
    adaptive = body.difficulty == "adaptive"
    topics = []
    for item in plan:
        difficulty, reason = resolve_difficulty(body.difficulty, item["row"],
                                                thresholds, now)
        topic = item["topic"]
        topics.append({
            "topic_id": topic.id, "title": topic.title,
            "unit": topic.unit.title if topic.unit else None,
            "difficulty": difficulty,
            "reason": f"{item['reason']} {reason}".strip(),
            "category": item["category"],
            "estimated_mastery": item["estimated_mastery"],
            "confidence": item["confidence"],
        })
    if adaptive:
        notes = [*notes, "Difficulty is set per topic from your own answers, so a topic "
                         "you have shown is not asked at the level you have passed."]
    return {"course_id": course_id, "mode": body.mode,
            "requested_difficulty": body.difficulty, "adaptive": adaptive,
            "topics": topics, "kinds": kinds, "notes": notes}


def exam_difficulty(topics: list[dict], requested: str) -> str:
    """The one difficulty stored on the exam row, which the column still requires.

    With adaptive or mixed difficulty every question also carries its own, which is what
    the mastery estimate reads. This is the summary for the list screen: the most
    demanding level the set actually contains, so the row never overstates the set.
    """
    if requested in DIFFICULTIES:
        return requested
    chosen = {topic["difficulty"] for topic in topics}
    for level in ("hard", "medium", "easy"):
        if level in chosen:
            return level
    return "medium"
