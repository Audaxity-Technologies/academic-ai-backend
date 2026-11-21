"""A question counts towards a topic only when something trustworthy said it does."""
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.models.question_topic_mapping import (
    AI_GENERATED, AUTHORITATIVE, PRACTICE_EXAM, PROVISIONAL, QUIZ_METADATA, REJECTED,
    TEACHER_APPROVED, TEACHER_ASSIGNED, QuestionTopicMapping,
)
from app.services import question_mapping_service as mapping
from app.services.question_mapping_service import (
    decide_mapping, exam_submitted_at, student_attempts, student_mapping_coverage,
    suggest_mapping, sync_exam_mappings,
)

NOW = datetime(2026, 11, 11, 9, 0, tzinfo=UTC)


def question(topic_id, prompt="Why?"):
    return {"topic_id": str(topic_id) if topic_id else None, "prompt": prompt,
            "options": ["a", "b", "c", "d"], "correct_index": 0, "explanation": "",
            "lecture_ids": []}


def answer(choice=0, correct=True):
    return {"choice": choice, "seconds": 5, "correct": correct, "correct_index": 0,
            "explanation": "", "lecture_ids": []}


def exam(questions, feedback=None, difficulty="medium", course_id=None, user_id=None):
    return SimpleNamespace(
        id=uuid4(), user_id=user_id or uuid4(), course_id=course_id or uuid4(),
        difficulty=difficulty, questions=questions, created_at=NOW,
        result={"submitted_at": NOW.isoformat(), "feedback": feedback}
        if feedback is not None else None,
    )


class FakeDb:
    """Enough of a Session for the read paths, with the writes recorded."""

    def __init__(self, exams=(), mappings=(), topics=()):
        self.exams = list(exams)
        self.mappings = list(mappings)
        self.topics = list(topics)
        self.inserted = []
        self.added = []
        self.committed = 0

    def scalars(self, statement):
        entity = statement.column_descriptions[0]["entity"]
        if entity is mapping.PracticeExam:
            return iter(self.exams)
        if entity is QuestionTopicMapping:
            return iter(self.mappings)
        return iter(self.topics)

    def scalar(self, statement):
        entity = statement.column_descriptions[0]["entity"]
        if entity is QuestionTopicMapping:
            return self.mappings[0] if self.mappings else None
        return self.exams[0] if self.exams else None

    def execute(self, statement):
        self.inserted.append(statement)
        return Mock()

    def add(self, row):
        self.added.append(row)

    def commit(self):
        self.committed += 1

    def refresh(self, row):
        pass


def test_the_generators_own_topic_is_recorded_as_authoritative_quiz_metadata():
    topic_id = uuid4()
    graded = exam([question(topic_id), question(topic_id)])
    db = FakeDb(topics=[topic_id])
    assert sync_exam_mappings(db, graded, known_topics={topic_id}) == 2
    values = db.inserted[0].compile().params
    assert values["provenance_m0"] == QUIZ_METADATA
    assert values["status_m0"] == AUTHORITATIVE
    assert values["confidence_m0"] == 1.0
    assert values["question_index_m1"] == 1


def test_a_question_whose_topic_is_not_in_the_course_stays_unmapped():
    stranger, mine = uuid4(), uuid4()
    legacy = exam([question(stranger), question(None), question("not-a-uuid"),
                   question(mine)])
    db = FakeDb()
    # Only the one topic that belongs to this course is recorded. The other three
    # questions keep working in the quiz; they simply never reach topic mastery.
    assert sync_exam_mappings(db, legacy, known_topics={mine}) == 1
    assert db.inserted[0].compile().params["question_index_m0"] == 3


def test_syncing_twice_records_nothing_new():
    topic_id = uuid4()
    db = FakeDb()
    graded = exam([question(topic_id)])
    sync_exam_mappings(db, graded, known_topics={topic_id})
    statement = db.inserted[0]
    # Idempotency is in the statement itself, so a repeat cannot double-count.
    assert statement._post_values_clause is not None
    assert "on conflict" in str(statement).casefold()
    assert "do nothing" in str(statement).casefold()


def test_only_authoritative_mappings_become_attempts():
    user_id, course_id, topic_id = uuid4(), uuid4(), uuid4()
    graded = exam([question(topic_id), question(topic_id), question(topic_id),
                   question(topic_id)],
                  feedback=[answer(correct=True), answer(correct=False),
                            answer(choice=None), answer(correct=True)],
                  user_id=user_id, course_id=course_id)
    rows = [
        QuestionTopicMapping(source_kind=PRACTICE_EXAM, source_id=graded.id,
                             question_index=0, topic_id=topic_id,
                             provenance=QUIZ_METADATA, status=AUTHORITATIVE),
        QuestionTopicMapping(source_kind=PRACTICE_EXAM, source_id=graded.id,
                             question_index=1, topic_id=topic_id,
                             provenance=AI_GENERATED, status=PROVISIONAL),
        QuestionTopicMapping(source_kind=PRACTICE_EXAM, source_id=graded.id,
                             question_index=2, topic_id=topic_id,
                             provenance=QUIZ_METADATA, status=AUTHORITATIVE),
        QuestionTopicMapping(source_kind=PRACTICE_EXAM, source_id=graded.id,
                             question_index=3, topic_id=topic_id,
                             provenance=TEACHER_ASSIGNED, status=REJECTED),
    ]
    db = FakeDb(exams=[graded], mappings=rows)
    attempts = student_attempts(db, user_id, course_id)
    # The provisional one, the rejected one and the unanswered one all contribute
    # nothing; the quiz itself still holds all four questions.
    assert [item.question_index for item in attempts] == [0]
    assert attempts[0].correct is True
    assert attempts[0].difficulty == "medium"
    assert attempts[0].answered_at == NOW


def test_unmapped_answers_are_reported_rather_than_hidden():
    user_id, course_id, topic_id = uuid4(), uuid4(), uuid4()
    graded = exam([question(topic_id), question(topic_id)],
                  feedback=[answer(), answer()], user_id=user_id, course_id=course_id)
    rows = [QuestionTopicMapping(source_kind=PRACTICE_EXAM, source_id=graded.id,
                                 question_index=0, topic_id=topic_id,
                                 provenance=QUIZ_METADATA, status=AUTHORITATIVE)]
    db = FakeDb(exams=[graded], mappings=rows)
    assert student_mapping_coverage(db, user_id, course_id) == {
        "answered_questions": 2, "mapped_questions": 1, "unmapped_questions": 1,
    }


def test_an_ai_mapping_is_provisional_whatever_its_confidence(monkeypatch):
    course_id, topic_id = uuid4(), uuid4()
    graded = exam([question(topic_id)], course_id=course_id)
    db = FakeDb(exams=[graded])
    monkeypatch.setattr(mapping, "course_topic_ids", lambda *_: {topic_id})
    result = suggest_mapping(db, course_id, graded.id, 0, topic_id, confidence=0.99)
    assert result["provenance"] == AI_GENERATED
    assert result["status"] == PROVISIONAL
    assert result["counts_towards_mastery"] is False
    assert db.added[0].status == PROVISIONAL


def test_a_teacher_approving_an_ai_mapping_makes_it_authoritative(monkeypatch):
    course_id, topic_id, teacher_id = uuid4(), uuid4(), uuid4()
    graded = exam([question(topic_id)], course_id=course_id)
    guess = QuestionTopicMapping(source_kind=PRACTICE_EXAM, source_id=graded.id,
                                 question_index=0, topic_id=topic_id,
                                 provenance=AI_GENERATED, status=PROVISIONAL,
                                 confidence=0.4)
    db = FakeDb(exams=[graded], mappings=[guess])
    monkeypatch.setattr(mapping, "course_topic_ids", lambda *_: {topic_id})
    result = decide_mapping(db, course_id, teacher_id, graded.id, 0, topic_id)
    assert result["provenance"] == TEACHER_APPROVED
    assert result["status"] == AUTHORITATIVE
    assert result["confidence"] == 1.0
    assert guess.decided_by == teacher_id


def test_a_teacher_choosing_a_different_topic_is_an_assignment(monkeypatch):
    course_id, guessed, chosen, teacher_id = uuid4(), uuid4(), uuid4(), uuid4()
    graded = exam([question(guessed)], course_id=course_id)
    guess = QuestionTopicMapping(source_kind=PRACTICE_EXAM, source_id=graded.id,
                                 question_index=0, topic_id=guessed,
                                 provenance=AI_GENERATED, status=PROVISIONAL)
    db = FakeDb(exams=[graded], mappings=[guess])
    monkeypatch.setattr(mapping, "course_topic_ids", lambda *_: {guessed, chosen})
    result = decide_mapping(db, course_id, teacher_id, graded.id, 0, chosen)
    assert result["provenance"] == TEACHER_ASSIGNED
    assert result["topic_id"] == chosen


def test_rejecting_leaves_the_question_in_the_quiz_but_out_of_mastery(monkeypatch):
    course_id, topic_id, teacher_id = uuid4(), uuid4(), uuid4()
    graded = exam([question(topic_id)], course_id=course_id)
    row = QuestionTopicMapping(source_kind=PRACTICE_EXAM, source_id=graded.id,
                               question_index=0, topic_id=topic_id,
                               provenance=QUIZ_METADATA, status=AUTHORITATIVE)
    db = FakeDb(exams=[graded], mappings=[row])
    monkeypatch.setattr(mapping, "course_topic_ids", lambda *_: {topic_id})
    result = decide_mapping(db, course_id, teacher_id, graded.id, 0, None, reject=True)
    assert result["status"] == REJECTED
    assert result["counts_towards_mastery"] is False
    assert graded.questions[0]["topic_id"] == str(topic_id)


def test_a_topic_from_another_course_is_refused(monkeypatch):
    course_id, outsider = uuid4(), uuid4()
    graded = exam([question(outsider)], course_id=course_id)
    db = FakeDb(exams=[graded])
    monkeypatch.setattr(mapping, "course_topic_ids", lambda *_: set())
    with pytest.raises(HTTPException) as refused:
        decide_mapping(db, course_id, uuid4(), graded.id, 0, outsider)
    assert refused.value.status_code == 422


def test_a_question_outside_the_course_is_not_found(monkeypatch):
    db = FakeDb(exams=[])
    with pytest.raises(HTTPException) as refused:
        decide_mapping(db, uuid4(), uuid4(), uuid4(), 0, uuid4())
    assert refused.value.status_code == 404


def test_the_answer_time_comes_from_the_submission():
    graded = exam([question(uuid4())], feedback=[answer()])
    assert exam_submitted_at(graded) == NOW
    ungraded = exam([question(uuid4())])
    assert exam_submitted_at(ungraded) == NOW
