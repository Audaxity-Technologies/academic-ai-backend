from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.practice_exam import ExamAnswer, ExamCreate, GeneratedExam
from app.services import practice_exam_service as practice

# Everything the student must not be handed before they answer.
ANSWER_FIELDS = {"correct_index", "correct_indexes", "correct_value", "tolerance",
                 "accepted", "explanation", "model_answer", "rubric_points",
                 "option_notes", "lecture_ids"}


def make_question(topic_id, **changes):
    return {"topic_id": str(topic_id), "prompt": "Which operation is atomic?",
            "options": ["A", "B", "C", "D"], "correct_index": 1,
            "explanation": "The operation commits as one unit.", "lecture_ids": [], **changes}


def test_public_questions_hide_answers_and_explanations():
    topic_id = uuid4()
    exam = SimpleNamespace(id=uuid4(), course_id=uuid4(), difficulty="easy", duration_minutes=None,
                           created_at=datetime.now(UTC), questions=[make_question(topic_id)], result=None)
    public = practice.detail(exam).model_dump()
    question = public["questions"][0]
    # The student needs the prompt, the options, the kind and how hard it is meant to
    # be. They must not get the marking scheme or the explanation.
    assert set(question) == {"topic_id", "prompt", "options", "kind", "difficulty"}
    assert not ANSWER_FIELDS & set(question)
    assert public["result"] is None
    assert public["submitted"] is False


def exam_for(questions, difficulty="easy", minutes=1):
    now = datetime.now(UTC)
    return SimpleNamespace(created_at=now - timedelta(minutes=2),
                           duration_minutes=minutes, difficulty=difficulty,
                           questions=questions), now


def test_grade_tracks_accuracy_time_and_deadline():
    topic_id = uuid4()
    exam, now = exam_for([make_question(topic_id), make_question(topic_id)])
    result = practice.grade(exam, [ExamAnswer(choice=1, seconds=12), ExamAnswer()], now)
    assert (result.score, result.total, result.late) == (1, 2, True)
    assert result.feedback[0].seconds == 12
    assert result.feedback[0].correct is True
    # Unanswered is not wrong: it was scored, and nothing was put down.
    assert result.feedback[1].correct is None
    assert result.unanswered == 1


def test_reject_malformed_question():
    with pytest.raises(ValidationError):
        GeneratedExam.model_validate({"questions": [make_question(uuid4(), options=["A", "a", "B", "C"])]})


def test_unselected_topic_rejected_without_saving(monkeypatch):
    course, topic = uuid4(), uuid4()
    db = Mock()
    db.scalar.return_value = None
    service = practice.PracticeExamService(db, SimpleNamespace(id=uuid4()))
    chosen = SimpleNamespace(id=topic, title="Atomicity", description=None, unit=None)
    monkeypatch.setattr(service, "select", lambda body, now: (
        [{"topic": chosen, "reason": "You chose this topic.", "row": None,
          "category": "not_assessed", "estimated_mastery": None, "confidence": None}],
        [],
    ))
    monkeypatch.setattr(service, "list_exams", lambda *_: [])
    monkeypatch.setattr(practice.llm_client, "generate_content", lambda **_: {
        "questions": [make_question(uuid4())],
    })
    with pytest.raises(HTTPException) as exc:
        service.create(ExamCreate(course_id=course, topic_ids=[topic], count=1))
    assert exc.value.status_code == 502
    db.add.assert_not_called()
    db.rollback.assert_called_once()


def test_a_mode_that_names_no_topics_is_refused():
    with pytest.raises(ValidationError):
        ExamCreate(course_id=uuid4(), topic_ids=[], mode="topics")
    with pytest.raises(ValidationError):
        ExamCreate(course_id=uuid4(), topic_ids=[], mode="unit")
    # A mode that chooses its own topics needs none named.
    assert ExamCreate(course_id=uuid4(), mode="weak_topics").topic_ids == []


def test_the_same_topic_cannot_be_chosen_twice():
    topic = uuid4()
    with pytest.raises(ValidationError):
        ExamCreate(course_id=uuid4(), topic_ids=[topic, topic])
