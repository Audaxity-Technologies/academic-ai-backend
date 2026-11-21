"""An explainable estimate of what one student understands of one syllabus topic.

Three rules shape everything here.

*Exposure is not understanding.* Lecture coverage is not an input. A topic taught in
every lecture of the course is `not_assessed` until the student answers a question that
is authoritatively about it, and `not_assessed` is reported apart from every weak
category, because not knowing is not the same as knowing badly.

*One answer is not understanding.* Confidence counts distinct questions, not attempts.
Below `MASTERY_MIN_DISTINCT_QUESTIONS` distinct questions the category is
`insufficient_evidence` whatever the score, so one easy question answered correctly never
reads as proficiency.

*A decaying estimate must not rewrite history.* What the student demonstrated, what they
are estimated to retain now, and when they should see the topic again are three separate
numbers. Only the first is stored as history, and it never goes down.

Every figure is reproducible: the stored row is a materialisation of a replay of the
graded answers already held on `practice_exams.result`. Nothing is copied, nothing is
incremented, and recomputing is therefore idempotent by construction.
"""
import logging
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select

from app.core.config import settings
from app.models.topic_mastery import (
    DEVELOPING, INSUFFICIENT_EVIDENCE, LEARNING, MASTERY_CATEGORIES, NOT_ASSESSED,
    PROFICIENT, STRONG, TopicMastery,
)
from app.services.flashcard_service import sm2
from app.services.question_mapping_service import (
    Attempt, student_attempts, student_mapping_coverage,
)
from app.services.syllabus_continuity_service import SUPERSEDED, TopicContinuity

logger = logging.getLogger(__name__)

DAY_SECONDS = 86400.0
# A review interval is chosen so recall sits around 90%, which fixes the decay constant
# relating an SM-2 interval in days to a retention half-life.
RETENTION_AT_INTERVAL = 0.9
DECAY = -math.log(RETENTION_AT_INTERVAL)

# Weaker categories first, so "worst first" ordering is a lookup rather than a rule.
CATEGORY_ORDER = {name: index for index, name in enumerate(MASTERY_CATEGORIES)}


@dataclass(frozen=True)
class MasteryThresholds:
    """What counts as evidence, and what each category means. Configurable."""

    half_life_days: float = 30.0
    recency_floor: float = 0.25
    confidence_questions: int = 5
    min_distinct_questions: int = 2
    learning_below: float = 0.50
    developing_below: float = 0.70
    strong_at: float = 0.85
    strong_confidence: float = 0.6
    review_retention: float = 0.7

    @classmethod
    def from_settings(cls) -> "MasteryThresholds":
        return cls(
            half_life_days=settings.MASTERY_RECENCY_HALF_LIFE_DAYS,
            recency_floor=settings.MASTERY_RECENCY_FLOOR,
            confidence_questions=settings.MASTERY_CONFIDENCE_QUESTIONS,
            min_distinct_questions=settings.MASTERY_MIN_DISTINCT_QUESTIONS,
            learning_below=settings.MASTERY_LEARNING_BELOW,
            developing_below=settings.MASTERY_DEVELOPING_BELOW,
            strong_at=settings.MASTERY_STRONG_AT,
            strong_confidence=settings.MASTERY_STRONG_CONFIDENCE,
            review_retention=settings.MASTERY_REVIEW_RETENTION,
        )

    def as_dict(self) -> dict:
        return {
            "recency_half_life_days": self.half_life_days,
            "recency_floor": self.recency_floor,
            "confidence_questions": self.confidence_questions,
            "min_distinct_questions": self.min_distinct_questions,
            "learning_below": self.learning_below,
            "developing_below": self.developing_below,
            "strong_at": self.strong_at,
            "strong_confidence": self.strong_confidence,
            "review_retention": self.review_retention,
        }


def recency_weight(age_days: float, thresholds: MasteryThresholds) -> float:
    """How much an answer given `age_days` ago still counts. Never zero."""
    if age_days <= 0:
        return 1.0
    decayed = 0.5 ** (age_days / thresholds.half_life_days)
    return max(thresholds.recency_floor, decayed)


def sm2_rating(attempt: Attempt) -> int:
    """Map a binary answer and the exam's difficulty onto an SM-2 rating.

    SM-2 treats anything below 3 as a lapse. A correct answer to a hard question is the
    strongest recall the data can express; a wrong answer to an easy one is the weakest.
    """
    if attempt.correct:
        return {"easy": 3, "medium": 4, "hard": 5}.get(attempt.difficulty, 4)
    return {"easy": 1, "medium": 2, "hard": 2}.get(attempt.difficulty, 2)


def category_for(estimate: float, distinct: int, confidence: float,
                 thresholds: MasteryThresholds) -> str:
    """Name a mastery level, refusing to claim more than the evidence supports."""
    if distinct == 0:
        return NOT_ASSESSED
    if distinct < thresholds.min_distinct_questions:
        return INSUFFICIENT_EVIDENCE
    if estimate < thresholds.learning_below:
        return LEARNING
    if estimate < thresholds.developing_below:
        return DEVELOPING
    if estimate < thresholds.strong_at or confidence < thresholds.strong_confidence:
        return PROFICIENT
    return STRONG


def evaluate(attempts: list[Attempt], now: datetime,
             thresholds: MasteryThresholds | None = None) -> dict:
    """Replay one topic's attempts in order and describe what they show.

    Pure: the same attempts and the same clock always give the same answer, which is what
    makes the update engine idempotent. `attempts` must be chronological.
    """
    thresholds = thresholds or MasteryThresholds.from_settings()
    state = {
        "attempts": 0, "correct": 0, "incorrect": 0, "distinct_questions": 0,
        "weighted_credit": 0.0, "weighted_total": 0.0,
        "estimated_mastery": 0.0, "confidence": 0.0, "category": NOT_ASSESSED,
        "demonstrated_mastery": 0.0, "demonstrated_at": None,
        "first_attempt_at": None, "last_attempt_at": None,
        "ease": 250, "repetitions": 0, "interval_days": 0, "next_review_at": None,
        "evidence": None,
    }
    if not attempts:
        state["evidence"] = {
            "thresholds": thresholds.as_dict(), "by_difficulty": {}, "attempts": 0,
            "explanation": ["No question authoritatively about this topic has been "
                            "answered, so nothing is claimed about it."],
        }
        return state

    seen_questions = set()
    by_difficulty: dict[str, dict[str, int]] = defaultdict(
        lambda: {"attempts": 0, "correct": 0})
    ease, repetitions, interval = 250, 0, 0
    demonstrated, demonstrated_at = 0.0, None
    correct = incorrect = 0

    for position, attempt in enumerate(attempts, 1):
        seen_questions.add(attempt.question_key)
        bucket = by_difficulty[attempt.difficulty]
        bucket["attempts"] += 1
        if attempt.correct:
            bucket["correct"] += 1
            correct += 1
        else:
            incorrect += 1
        ease, repetitions, interval = sm2(ease, repetitions, interval,
                                          sm2_rating(attempt))
        # What the estimate was at the moment of this attempt, which is what the student
        # had demonstrated by then. Recorded as the historical high-water mark, but only
        # once there is enough evidence to claim anything: a single correct answer is
        # not a demonstration to be remembered forever.
        if len(seen_questions) >= thresholds.min_distinct_questions:
            snapshot = weighted_estimate(attempts[:position], attempt.answered_at,
                                         thresholds)
            if snapshot > demonstrated:
                demonstrated, demonstrated_at = snapshot, attempt.answered_at

    credit, total = weighted_totals(attempts, now, thresholds)
    estimate = credit / total if total else 0.0
    distinct = len(seen_questions)
    confidence = min(1.0, distinct / thresholds.confidence_questions)
    category = category_for(estimate, distinct, confidence, thresholds)
    last = attempts[-1].answered_at

    state.update({
        "attempts": len(attempts), "correct": correct, "incorrect": incorrect,
        "distinct_questions": distinct,
        "weighted_credit": round(credit, 4), "weighted_total": round(total, 4),
        "estimated_mastery": round(estimate, 4), "confidence": round(confidence, 4),
        "category": category,
        "demonstrated_mastery": round(demonstrated, 4),
        "demonstrated_at": demonstrated_at,
        "first_attempt_at": attempts[0].answered_at, "last_attempt_at": last,
        "ease": ease, "repetitions": repetitions, "interval_days": interval,
        "next_review_at": last + timedelta(days=max(1, interval)),
        "evidence": {
            "thresholds": thresholds.as_dict(),
            "attempts": len(attempts), "correct": correct, "incorrect": incorrect,
            "distinct_questions": distinct,
            "by_difficulty": {key: dict(value) for key, value in
                              sorted(by_difficulty.items())},
            "weighted_credit": round(credit, 4), "weighted_total": round(total, 4),
            "explanation": explain(len(attempts), correct, distinct, estimate,
                                   confidence, category, by_difficulty, thresholds),
        },
    })
    return state


def weighted_totals(attempts, now: datetime, thresholds: MasteryThresholds):
    credit = total = 0.0
    for attempt in attempts:
        age = max(0.0, (now - attempt.answered_at).total_seconds() / DAY_SECONDS)
        weight = attempt.weight * recency_weight(age, thresholds)
        total += weight
        if attempt.correct:
            credit += weight
    return credit, total


def weighted_estimate(attempts, now: datetime, thresholds: MasteryThresholds) -> float:
    credit, total = weighted_totals(attempts, now, thresholds)
    return credit / total if total else 0.0


def explain(attempts, correct, distinct, estimate, confidence, category,
            by_difficulty, thresholds) -> list[str]:
    """Plain statements of the facts the category came from. No claim beyond them."""
    lines = [
        f"{correct} of {attempts} answered question"
        f"{'' if attempts == 1 else 's'} correct, across {distinct} distinct "
        f"question{'' if distinct == 1 else 's'}.",
    ]
    for difficulty, counts in sorted(by_difficulty.items()):
        lines.append(f"{counts['correct']} of {counts['attempts']} {difficulty} "
                     f"question{'' if counts['attempts'] == 1 else 's'} correct.")
    lines.append("Recent answers count for more than older ones; a correct hard question "
                 "counts for more than a correct easy one.")
    if category == INSUFFICIENT_EVIDENCE:
        lines.append(f"Fewer than {thresholds.min_distinct_questions} distinct questions, "
                     "so no level is claimed yet.")
    elif category == PROFICIENT and estimate >= thresholds.strong_at:
        lines.append(f"The score is high, but {distinct} distinct question"
                     f"{'' if distinct == 1 else 's'} is thin evidence for it.")
    lines.append(f"Confidence {round(confidence * 100)}% from distinct questions "
                 f"answered, out of {thresholds.confidence_questions} needed for full "
                 "confidence.")
    return lines


# --- Retention, kept apart from history -----------------------------------------------

def stability_days(interval_days: int) -> float:
    return max(interval_days, 1) / DECAY


def retained_fraction(row, now: datetime) -> float | None:
    """How much of what was demonstrated is likely to have survived, as a fraction.

    This is the decay alone, independent of how much was demonstrated in the first
    place. It is what decides whether a topic has *faded*, which is a different question
    from whether it was ever known well.
    """
    if row.last_attempt_at is None or not row.attempts:
        return None
    last = row.last_attempt_at
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    elapsed = max(0.0, (now - last).total_seconds() / DAY_SECONDS)
    return min(1.0, math.exp(-elapsed / stability_days(row.interval_days)))


def estimated_retention(row, now: datetime) -> float | None:
    """How much of the demonstrated understanding is likely to survive right now.

    The decayed fraction applied to what was demonstrated. Derived, never stored, and
    never written back over `demonstrated_mastery`.
    """
    fraction = retained_fraction(row, now)
    if fraction is None:
        return None
    return round(fraction * row.demonstrated_mastery, 4)


def review_state(row, now: datetime, thresholds: MasteryThresholds) -> dict:
    """Whether this topic has faded enough to be worth seeing again.

    Deliberately asked of the *fraction retained*, not of the absolute estimate. A topic
    demonstrated at 60% would otherwise sit permanently below a 70% bar and read as
    "due for review" forever, which would confuse never having known something well
    with having forgotten it. Weakness is reported as weakness, by category; this says
    only that time has passed since the student last showed it.
    """
    retention = estimated_retention(row, now)
    fraction = retained_fraction(row, now)
    due_at = row.next_review_at
    if due_at is not None and due_at.tzinfo is None:
        due_at = due_at.replace(tzinfo=UTC)
    overdue_days = None
    if due_at is not None:
        overdue_days = round(max(0.0, (now - due_at).total_seconds() / DAY_SECONDS), 2)
    return {
        "estimated_retention": retention,
        "retained_fraction": round(fraction, 4) if fraction is not None else None,
        "next_review_at": due_at,
        "due_for_review": bool(due_at is not None and now >= due_at)
        or bool(fraction is not None and fraction < thresholds.review_retention),
        "overdue_days": overdue_days,
        "interval_days": row.interval_days,
    }


# --- The update engine ----------------------------------------------------------------

def recompute_course_mastery(db, user_id: UUID, course_id: UUID, document_id,
                             *, now=None, commit=True) -> dict:
    """Rebuild this student's mastery rows for one syllabus version from the attempts.

    Driven by quiz submission, but safe to run at any time and any number of times:
    every row is replaced by a replay of the authoritative records, so processing the
    same attempt twice cannot double-count it. No answer is modified and no attempt is
    deleted; `practice_exams` is only read.
    """
    now = now or datetime.now(UTC)
    thresholds = MasteryThresholds.from_settings()
    continuity = TopicContinuity(db, course_id, document_id)

    grouped: dict[UUID, list[Attempt]] = defaultdict(list)
    carried = set()
    unattributed = 0
    for attempt in student_attempts(db, user_id, course_id):
        status, current = continuity.resolve(attempt.topic_id)
        if current is None:
            # The topic this question was about has no counterpart in this version.
            # Its history stays where it is rather than landing on an unrelated topic.
            unattributed += 1
            continue
        if status == SUPERSEDED:
            carried.add(current)
        grouped[current].append(attempt)

    existing = {row.topic_id: row for row in db.scalars(mastery_query(
        user_id, course_id, document_id))}
    for topic_id, attempts in grouped.items():
        state = evaluate(attempts, now, thresholds)
        state["evidence"] = {**(state["evidence"] or {}),
                             "includes_superseded_work": topic_id in carried}
        row = existing.pop(topic_id, None)
        if row is None:
            row = TopicMastery(user_id=user_id, course_id=course_id,
                               syllabus_document_id=document_id, topic_id=topic_id)
            db.add(row)
        for key, value in state.items():
            setattr(row, key, value)
        row.computed_at = now
    for stale in existing.values():
        # Nothing is authoritatively about this topic any more, so there is nothing to
        # report. The attempts themselves are untouched and a later recompute rebuilds
        # the row identically.
        db.delete(stale)
    if commit:
        db.commit()
    return {"topics": len(grouped), "unattributed_attempts": unattributed,
            "removed": len(existing)}


def mastery_query(user_id: UUID, course_id: UUID, document_id):
    query = select(TopicMastery).where(TopicMastery.user_id == user_id,
                                       TopicMastery.course_id == course_id)
    if document_id is None:
        return query.where(TopicMastery.syllabus_document_id.is_(None))
    return query.where(TopicMastery.syllabus_document_id == document_id)


def mastery_rows(db, user_id: UUID, course_id: UUID, document_id) -> dict[UUID, TopicMastery]:
    return {row.topic_id: row for row in db.scalars(mastery_query(
        user_id, course_id, document_id))}


def refresh_after_submission(db, exam) -> None:
    """Keep mastery current after a quiz is graded, without ever failing the quiz.

    Called once the submission has been committed. A failure here leaves the student's
    answers exactly as they were saved and is logged; the next recompute repairs it,
    because the engine rebuilds from the attempts rather than accumulating.
    """
    from app.services.syllabus_alignment_service import active_version

    try:
        document_id = active_version(db, exam.course_id)
        recompute_course_mastery(db, exam.user_id, exam.course_id, document_id)
        if document_id is not None:
            # The legacy scope holds work against manual topics, which a confirmed
            # version does not contain.
            recompute_course_mastery(db, exam.user_id, exam.course_id, None)
    except Exception:
        db.rollback()
        logger.warning("Mastery recompute failed for exam %s", exam.id, exc_info=True)


def mapping_coverage(db, user_id: UUID, course_id: UUID) -> dict:
    return student_mapping_coverage(db, user_id, course_id)
