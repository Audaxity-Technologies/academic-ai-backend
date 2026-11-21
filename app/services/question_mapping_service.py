"""Reliable, provenanced mapping from a stored question to a syllabus topic.

A practice question records its `topic_id` inside the exam's JSONB payload. That payload
is what the quiz reads and what grading zips against its feedback, so it is left exactly
as it is. What it cannot do is say where the topic came from, or be corrected without
editing stored student work. `question_topic_mappings` carries that decision beside it.

The rules this module enforces:

* only an `authoritative` mapping may contribute to topic mastery;
* an AI-inferred mapping is written as `provisional` whatever its confidence, and only a
  teacher approving it makes it authoritative, as `teacher_approved`;
* a sync never overwrites a decision a teacher already made;
* a question that cannot be mapped is still a question. It stays in the quiz, it is still
  graded, and it is reported as unmapped rather than quietly dropped.
"""
import logging
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.models.practice_exam import PracticeExam
from app.models.question_topic_mapping import (
    AI_GENERATED, AUTHORITATIVE, PRACTICE_EXAM, PROVISIONAL, QUIZ_METADATA, REJECTED,
    TEACHER_APPROVED, TEACHER_ASSIGNED, QuestionTopicMapping,
)
from app.models.syllabus import SyllabusTopic
from app.services.practice_grading import question_difficulty, was_correct
from app.services.syllabus_continuity_service import parse_topic_id

logger = logging.getLogger(__name__)

# How much a question of each difficulty is worth as evidence. Answering a hard question
# correctly says more than answering an easy one; missing an easy one says more than
# missing a hard one.
DIFFICULTY_WEIGHTS = {"easy": 0.7, "medium": 1.0, "hard": 1.3}
DEFAULT_DIFFICULTY_WEIGHT = 1.0


def difficulty_weight(difficulty) -> float:
    return DIFFICULTY_WEIGHTS.get(difficulty, DEFAULT_DIFFICULTY_WEIGHT)


@dataclass(frozen=True)
class Attempt:
    """One graded answer to one authoritatively mapped question."""

    topic_id: UUID
    correct: bool
    difficulty: str
    answered_at: datetime
    source_kind: str
    source_id: UUID
    question_index: int

    @property
    def weight(self) -> float:
        return difficulty_weight(self.difficulty)

    @property
    def question_key(self) -> tuple[str, UUID, int]:
        return (self.source_kind, self.source_id, self.question_index)


def course_topic_ids(db, course_id: UUID) -> set[UUID]:
    """Every topic UUID belonging to this course, across all of its versions."""
    return set(db.scalars(select(SyllabusTopic.id)
                          .where(SyllabusTopic.course_id == course_id)))


def exam_submitted_at(exam) -> datetime:
    """When the exam was graded, falling back to when it was created."""
    raw = (exam.result or {}).get("submitted_at")
    if isinstance(raw, str):
        try:
            value = datetime.fromisoformat(raw)
        except ValueError:
            value = None
        if value is not None:
            return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=UTC)
    created = exam.created_at
    if created is None:
        return datetime.now(UTC)
    return created if created.tzinfo else created.replace(tzinfo=UTC)


def sync_exam_mappings(db, exam, *, known_topics=None) -> int:
    """Record the generator's own topic choice for each question of one exam.

    The practice exam service only accepts topic IDs it supplied from the course's
    syllabus and rejects a generated question naming any other, so the stored `topic_id`
    is a deliberate selection rather than a guess, and it is recorded as authoritative
    `quiz_metadata`. A question whose topic is missing, malformed or belongs to another
    course gets no row and is reported as unmapped.

    Inserting on conflict does nothing, so running this twice on the same exam changes
    nothing and a teacher's later decision is never overwritten.
    """
    topics = course_topic_ids(db, exam.course_id) if known_topics is None else known_topics
    rows = []
    for index, question in enumerate(exam.questions or ()):
        topic_id = parse_topic_id((question or {}).get("topic_id"))
        if topic_id is None or topic_id not in topics:
            continue
        rows.append({
            "course_id": exam.course_id, "source_kind": PRACTICE_EXAM,
            "source_id": exam.id, "question_index": index, "topic_id": topic_id,
            "provenance": QUIZ_METADATA, "status": AUTHORITATIVE, "confidence": 1.0,
        })
    if not rows:
        return 0
    statement = insert(QuestionTopicMapping).values(rows)
    db.execute(statement.on_conflict_do_nothing(
        constraint="uq_question_topic_mappings_question",
    ))
    return len(rows)


def backfill_course_mappings(db, course_id: UUID) -> dict:
    """Record mappings for exams that existed before this table did.

    Reads only. Writes only new mapping rows; no exam, question or answer is touched.
    """
    topics = course_topic_ids(db, course_id)
    exams = list(db.scalars(select(PracticeExam)
                            .where(PracticeExam.course_id == course_id)))
    recorded = sum(sync_exam_mappings(db, exam, known_topics=topics) for exam in exams)
    questions = sum(len(exam.questions or ()) for exam in exams)
    return {"exams": len(exams), "questions": questions, "mapped": recorded,
            "unmapped": questions - recorded}


def mappings_for_exams(db, exam_ids) -> dict[tuple[str, UUID, int], QuestionTopicMapping]:
    ids = list(exam_ids)
    if not ids:
        return {}
    rows = db.scalars(select(QuestionTopicMapping).where(
        QuestionTopicMapping.source_kind == PRACTICE_EXAM,
        QuestionTopicMapping.source_id.in_(ids),
    ))
    return {(row.source_kind, row.source_id, row.question_index): row for row in rows}


def student_attempts(db, user_id: UUID, course_id: UUID) -> list[Attempt]:
    """Every graded answer this student gave to an authoritatively mapped question.

    The authoritative record stays `practice_exams.result`; this reads it and nothing is
    copied anywhere. Unanswered questions are not attempts, and a question with no
    authoritative mapping contributes nothing.
    """
    exams = list(db.scalars(select(PracticeExam).where(
        PracticeExam.user_id == user_id, PracticeExam.course_id == course_id,
        PracticeExam.result.is_not(None),
    )))
    mappings = mappings_for_exams(db, (exam.id for exam in exams))
    attempts = []
    for exam in exams:
        answered_at = exam_submitted_at(exam)
        feedback = (exam.result or {}).get("feedback") or []
        for index, answer in enumerate(feedback):
            if index >= len(exam.questions or ()):
                break
            # `was_correct` is None for anything that was not marked — an unanswered
            # question, or an open response nobody scored. Neither is evidence of a
            # mistake, so neither becomes an attempt.
            correct = was_correct(answer)
            if correct is None:
                continue
            mapping = mappings.get((PRACTICE_EXAM, exam.id, index))
            if mapping is None or mapping.status != AUTHORITATIVE:
                continue
            attempts.append(Attempt(
                topic_id=mapping.topic_id, correct=correct,
                # The question's own difficulty where it has one, so a mixed set is
                # weighed question by question rather than all at the set's level.
                difficulty=question_difficulty(exam.questions[index], exam.difficulty),
                answered_at=answered_at,
                source_kind=PRACTICE_EXAM, source_id=exam.id, question_index=index,
            ))
    attempts.sort(key=lambda item: (item.answered_at, str(item.source_id),
                                    item.question_index))
    return attempts


def student_mapping_coverage(db, user_id: UUID, course_id: UUID) -> dict:
    """How much of this student's answered practice could be attributed to a topic."""
    exams = list(db.scalars(select(PracticeExam).where(
        PracticeExam.user_id == user_id, PracticeExam.course_id == course_id,
        PracticeExam.result.is_not(None),
    )))
    mappings = mappings_for_exams(db, (exam.id for exam in exams))
    answered = mapped = 0
    for exam in exams:
        for index, answer in enumerate((exam.result or {}).get("feedback") or []):
            if index >= len(exam.questions or ()) or was_correct(answer) is None:
                continue
            answered += 1
            mapping = mappings.get((PRACTICE_EXAM, exam.id, index))
            if mapping is not None and mapping.status == AUTHORITATIVE:
                mapped += 1
    return {"answered_questions": answered, "mapped_questions": mapped,
            "unmapped_questions": answered - mapped}


# --- Teacher review -------------------------------------------------------------------

def course_question_mappings(db, course_id: UUID, *, status=None, limit=200) -> dict:
    """Every question of this course's practice exams and the topic it is attributed to.

    Questions are generated from the course's own syllabus, so their prompts are shown to
    the course teacher for review. No student is named: the mapping is a property of the
    question, not of whoever answered it.
    """
    exams = list(db.scalars(select(PracticeExam)
                            .where(PracticeExam.course_id == course_id)
                            .order_by(PracticeExam.created_at.desc())
                            .limit(limit)))
    mappings = mappings_for_exams(db, (exam.id for exam in exams))
    titles = dict(db.execute(select(SyllabusTopic.id, SyllabusTopic.title)
                             .where(SyllabusTopic.course_id == course_id)).all())
    items = []
    counts = Counter()
    for exam in exams:
        for index, question in enumerate(exam.questions or ()):
            mapping = mappings.get((PRACTICE_EXAM, exam.id, index))
            state = mapping.status if mapping is not None else "unmapped"
            counts[state] += 1
            if status is not None and state != status:
                continue
            items.append({
                "source_kind": PRACTICE_EXAM, "source_id": exam.id,
                "question_index": index,
                "prompt": (question or {}).get("prompt", ""),
                "difficulty": exam.difficulty,
                "topic_id": mapping.topic_id if mapping else None,
                "topic_title": titles.get(mapping.topic_id) if mapping else None,
                "provenance": mapping.provenance if mapping else None,
                "status": state,
                "confidence": mapping.confidence if mapping else None,
                "counts_towards_mastery": bool(mapping and mapping.status == AUTHORITATIVE),
            })
    return {
        "course_id": course_id, "total_questions": sum(counts.values()),
        "authoritative": counts[AUTHORITATIVE], "provisional": counts[PROVISIONAL],
        "rejected": counts[REJECTED], "unmapped": counts["unmapped"],
        "items": items,
    }


def locate_question(db, course_id: UUID, source_id: UUID, question_index: int):
    exam = db.scalar(select(PracticeExam).where(
        PracticeExam.id == source_id, PracticeExam.course_id == course_id,
    ))
    if exam is None or question_index >= len(exam.questions or ()):
        raise HTTPException(404, "Question not found in this course")
    return exam


def decide_mapping(db, course_id: UUID, teacher_id: UUID, source_id: UUID,
                   question_index: int, topic_id, *, reject=False) -> dict:
    """Record a teacher's decision about which topic a question is about.

    Assigning or approving a topic makes the mapping authoritative. Rejecting leaves the
    question unmapped: still in the quiz, still graded, not counted towards any topic.
    """
    locate_question(db, course_id, source_id, question_index)
    existing = db.scalar(select(QuestionTopicMapping).where(
        QuestionTopicMapping.source_kind == PRACTICE_EXAM,
        QuestionTopicMapping.source_id == source_id,
        QuestionTopicMapping.question_index == question_index,
    ))
    if reject:
        if existing is None:
            raise HTTPException(404, "This question has no mapping to reject")
        existing.status = REJECTED
        existing.decided_by = teacher_id
        existing.decided_at = datetime.now(UTC)
        db.commit()
        return describe_mapping(existing)
    if topic_id is None:
        raise HTTPException(422, "Choose a topic from this course")
    if topic_id not in course_topic_ids(db, course_id):
        raise HTTPException(422, "Choose a topic from this course")
    provenance = (TEACHER_APPROVED
                  if existing is not None and existing.provenance == AI_GENERATED
                  and existing.topic_id == topic_id else TEACHER_ASSIGNED)
    if existing is None:
        existing = QuestionTopicMapping(
            course_id=course_id, source_kind=PRACTICE_EXAM, source_id=source_id,
            question_index=question_index, topic_id=topic_id,
        )
        db.add(existing)
    existing.topic_id = topic_id
    existing.provenance = provenance
    existing.status = AUTHORITATIVE
    existing.confidence = 1.0
    existing.decided_by = teacher_id
    existing.decided_at = datetime.now(UTC)
    db.commit()
    db.refresh(existing)
    return describe_mapping(existing)


def suggest_mapping(db, course_id: UUID, source_id: UUID, question_index: int,
                    topic_id: UUID, confidence: float) -> dict:
    """Record an inferred mapping. Provisional whatever its confidence.

    Nothing promotes this row on its own: the database refuses an `ai_generated` row in
    the `authoritative` state, so a model's guess reaches mastery only once a teacher has
    approved it.
    """
    locate_question(db, course_id, source_id, question_index)
    if topic_id not in course_topic_ids(db, course_id):
        raise HTTPException(422, "Choose a topic from this course")
    existing = db.scalar(select(QuestionTopicMapping).where(
        QuestionTopicMapping.source_kind == PRACTICE_EXAM,
        QuestionTopicMapping.source_id == source_id,
        QuestionTopicMapping.question_index == question_index,
    ))
    if existing is not None:
        # Never downgrade a decision that already exists.
        return describe_mapping(existing)
    mapping = QuestionTopicMapping(
        course_id=course_id, source_kind=PRACTICE_EXAM, source_id=source_id,
        question_index=question_index, topic_id=topic_id, provenance=AI_GENERATED,
        status=PROVISIONAL, confidence=max(0.0, min(1.0, confidence)),
    )
    db.add(mapping)
    db.commit()
    db.refresh(mapping)
    return describe_mapping(mapping)


def describe_mapping(mapping: QuestionTopicMapping) -> dict:
    return {
        "source_kind": mapping.source_kind, "source_id": mapping.source_id,
        "question_index": mapping.question_index, "topic_id": mapping.topic_id,
        "provenance": mapping.provenance, "status": mapping.status,
        "confidence": mapping.confidence,
        "counts_towards_mastery": mapping.status == AUTHORITATIVE,
    }


def forget_exam_mappings(db, exam_id: UUID) -> None:
    db.execute(delete(QuestionTopicMapping).where(
        QuestionTopicMapping.source_kind == PRACTICE_EXAM,
        QuestionTopicMapping.source_id == exam_id,
    ))
