"""Questions that can be marked are marked; the rest are practised, never scored."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.models.question_topic_mapping import (
    AUTHORITATIVE, PRACTICE_EXAM, QUIZ_METADATA, QuestionTopicMapping,
)
from app.models.topic_mastery import (
    DEVELOPING, INSUFFICIENT_EVIDENCE, LEARNING, NOT_ASSESSED, PROFICIENT, STRONG,
    TopicMastery,
)
from app.schemas.practice_exam import ExamAnswer, ExamCreate, GeneratedExam
from app.services import practice_exam_service as practice
from app.services import practice_selection_service as selection
from app.services.practice_grading import (
    AUTO_GRADED_KINDS, OPEN_RESPONSE_KINDS, grade_answer, is_incorrect, is_scored,
    normalize, question_difficulty, question_kind, rubric_coverage, summarize_result,
    was_answered, was_correct,
)
from app.services.topic_mastery_service import MasteryThresholds

NOW = datetime(2026, 11, 12, 12, 0, tzinfo=UTC)
THRESHOLDS = MasteryThresholds()


def graded(question, answer, exam_difficulty="medium"):
    return grade_answer(question, answer, exam_difficulty)


# --- Nothing about a stored question changes ------------------------------------------

def test_a_stored_question_with_no_kind_is_still_a_single_choice():
    legacy = {"topic_id": str(uuid4()), "prompt": "Why?",
              "options": ["A", "B", "C", "D"], "correct_index": 1,
              "explanation": "Because.", "lecture_ids": []}
    assert question_kind(legacy) == "single_choice"
    # And it inherits the exam's difficulty, which is where difficulty used to live.
    assert question_difficulty(legacy, "hard") == "hard"
    right = graded(legacy, ExamAnswer(choice=1), "hard")
    assert (right["correct"], right["graded"], right["difficulty"]) == (True, True, "hard")
    wrong = graded(legacy, ExamAnswer(choice=0), "hard")
    assert wrong["correct"] is False
    assert wrong["expected"] == "B"


def test_a_question_with_its_own_difficulty_overrides_the_exam():
    question = {"options": ["A", "B"], "correct_index": 0, "kind": "true_false",
                "difficulty": "easy"}
    assert question_difficulty(question, "hard") == "easy"
    # An unrecognised value falls back rather than being trusted.
    assert question_difficulty({"difficulty": "brutal"}, "medium") == "medium"


# --- Each kind is marked by its own rule ----------------------------------------------

def test_multiple_select_needs_every_right_option_and_no_wrong_one():
    question = {"kind": "multiple_select", "options": ["A", "B", "C", "D"],
                "correct_indexes": [0, 2], "explanation": ""}
    assert graded(question, ExamAnswer(selected=[0, 2]))["correct"] is True
    assert graded(question, ExamAnswer(selected=[2, 0]))["correct"] is True
    partial = graded(question, ExamAnswer(selected=[0]))
    assert partial["correct"] is False
    assert "missed C" in partial["why_wrong"]
    extra = graded(question, ExamAnswer(selected=[0, 1, 2]))
    assert extra["correct"] is False
    assert "also selected B" in extra["why_wrong"]
    assert graded(question, ExamAnswer(selected=[0, 2]))["expected"] == "A, C"


def test_true_or_false_is_a_two_option_choice():
    question = {"kind": "true_false", "options": ["True", "False"],
                "correct_index": 1, "explanation": ""}
    assert graded(question, ExamAnswer(choice=1))["correct"] is True
    assert graded(question, ExamAnswer(choice=0))["correct"] is False
    assert graded(question, ExamAnswer(choice=1))["expected"] == "False"


def test_a_number_is_right_within_its_tolerance():
    question = {"kind": "numeric", "correct_value": 9.81, "tolerance": 0.05,
                "unit": "m/s^2", "explanation": ""}
    assert graded(question, ExamAnswer(value=9.8))["correct"] is True
    assert graded(question, ExamAnswer(value=9.84))["correct"] is True
    missed = graded(question, ExamAnswer(value=10.2))
    assert missed["correct"] is False
    assert "9.81" in missed["why_wrong"]
    assert "± 0.05" in graded(question, ExamAnswer(value=9.8))["expected"]
    # No tolerance means exact.
    exact = {"kind": "numeric", "correct_value": 4, "explanation": ""}
    assert graded(exact, ExamAnswer(value=4))["correct"] is True
    assert graded(exact, ExamAnswer(value=4.01))["correct"] is False


def test_a_blank_accepts_the_spellings_it_was_given():
    question = {"kind": "fill_blank", "accepted": ["Normalisation", "normalization"],
                "explanation": ""}
    for written in ("normalisation", "  Normalization  ", "NORMALISATION"):
        assert graded(question, ExamAnswer(text=written))["correct"] is True, written
    assert graded(question, ExamAnswer(text="denormalisation"))["correct"] is False
    assert graded(question, ExamAnswer(text="normalisation."))["correct"] is True


def test_normalisation_folds_case_accents_and_punctuation():
    assert normalize("Café, résumé!") == normalize("cafe resume")
    assert normalize("  two   spaces ") == "two spaces"
    assert normalize(None) == ""


# --- An open response is never scored -------------------------------------------------

def test_an_open_response_is_practised_and_not_marked():
    question = {"kind": "short_answer", "explanation": "",
                "model_answer": "Normalisation removes redundancy by splitting tables.",
                "rubric_points": ["removes redundancy", "splits tables",
                                  "avoids update anomalies"]}
    entry = graded(question, ExamAnswer(text="It splits tables so there is less "
                                             "redundancy in the schema."))
    assert entry["graded"] is False
    # Not False. Nobody marked it, which is a different statement.
    assert entry["correct"] is None
    assert entry["model_answer"] == question["model_answer"]
    covered = {point["point"]: point["mentioned"] for point in entry["rubric"]}
    assert covered["splits tables"] is True
    assert covered["avoids update anomalies"] is False
    assert is_scored(entry) is False
    assert was_correct(entry) is None
    assert is_incorrect(entry) is False


def test_rubric_coverage_is_absent_when_there_is_nothing_to_compare():
    assert rubric_coverage({"kind": "long_answer"}, "anything") is None
    assert rubric_coverage({"rubric_points": []}, "anything") is None


def test_an_unscored_question_is_outside_the_score_denominator():
    feedback = [
        {"kind": "single_choice", "graded": True, "correct": True, "choice": 0},
        {"kind": "single_choice", "graded": True, "correct": False, "choice": 1},
        {"kind": "single_choice", "graded": True, "correct": None},
        {"kind": "short_answer", "graded": False, "correct": None, "text": "words"},
        {"kind": "long_answer", "graded": False, "correct": None},
    ]
    assert summarize_result(feedback) == {
        "score": 1, "total": 3, "unanswered": 1,
        "open_responses": 2, "answered_open_responses": 1,
    }


def test_reading_an_answer_knows_every_response_field():
    assert was_answered({"choice": 0}) is True
    assert was_answered({"selected": [1]}) is True
    assert was_answered({"value": 0.0}) is True
    assert was_answered({"text": "a"}) is True
    assert was_answered({"text": "   "}) is False
    assert was_answered({"selected": []}) is False
    assert was_answered({}) is False


def test_only_a_marked_and_answered_mistake_counts_as_incorrect():
    assert is_incorrect({"kind": "single_choice", "choice": 0, "correct": False}) is True
    # Unanswered.
    assert is_incorrect({"kind": "single_choice", "correct": False}) is False
    # Unscored.
    assert is_incorrect({"kind": "short_answer", "graded": False, "text": "x"}) is False


# --- Open responses never reach mastery -----------------------------------------------

def test_mastery_counts_only_marked_answers(monkeypatch):
    from app.services import question_mapping_service as mapping

    user_id, course_id, topic_id = uuid4(), uuid4(), uuid4()
    questions = [
        {"topic_id": str(topic_id), "kind": "single_choice", "difficulty": "hard"},
        {"topic_id": str(topic_id), "kind": "short_answer"},
        {"topic_id": str(topic_id), "kind": "single_choice", "difficulty": "easy"},
    ]
    exam = SimpleNamespace(
        id=uuid4(), user_id=user_id, course_id=course_id, difficulty="medium",
        created_at=NOW, questions=questions,
        result={"submitted_at": NOW.isoformat(), "feedback": [
            {"kind": "single_choice", "graded": True, "choice": 0, "correct": True},
            {"kind": "short_answer", "graded": False, "text": "an essay",
             "correct": None},
            {"kind": "single_choice", "graded": True, "choice": 1, "correct": False},
        ]})
    rows = [
        QuestionTopicMapping(source_kind=PRACTICE_EXAM, source_id=exam.id,
                             question_index=index, topic_id=topic_id,
                             provenance=QUIZ_METADATA, status=AUTHORITATIVE)
        for index in range(3)
    ]

    class Db:
        def scalars(self, statement):
            entity = statement.column_descriptions[0]["entity"]
            return iter([exam] if entity is mapping.PracticeExam else rows)

    attempts = mapping.student_attempts(Db(), user_id, course_id)
    # The open response is mapped to the topic and was answered, yet it is not an
    # attempt, because nothing marked it.
    assert [item.question_index for item in attempts] == [0, 2]
    # Each attempt carries its own question's difficulty, not the exam's.
    assert [item.difficulty for item in attempts] == ["hard", "easy"]
    assert [item.correct for item in attempts] == [True, False]


# --- Difficulty chosen from the student's own answers ---------------------------------

def mastery(category, **values):
    defaults = {"attempts": 6, "correct": 4, "incorrect": 2, "distinct_questions": 5,
                "estimated_mastery": 0.7, "confidence": 1.0,
                "demonstrated_mastery": 0.7, "interval_days": 6,
                "last_attempt_at": NOW - timedelta(days=1)}
    return TopicMastery(user_id=uuid4(), course_id=uuid4(), topic_id=uuid4(),
                        category=category, **{**defaults, **values})


def test_adaptive_difficulty_starts_easy_with_no_evidence():
    level, reason = selection.adaptive_difficulty(None, THRESHOLDS, NOW)
    assert level == "easy"
    assert "not answered a question about this topic yet" in reason
    untouched = mastery(NOT_ASSESSED, attempts=0, correct=0, incorrect=0,
                        distinct_questions=0, estimated_mastery=0.0,
                        demonstrated_mastery=0.0, last_attempt_at=None)
    assert selection.adaptive_difficulty(untouched, THRESHOLDS, NOW)[0] == "easy"


def test_adaptive_difficulty_steps_up_only_on_strong_evidence():
    assert selection.adaptive_difficulty(mastery(LEARNING), THRESHOLDS, NOW)[0] == "easy"
    assert selection.adaptive_difficulty(mastery(DEVELOPING), THRESHOLDS, NOW)[0] == "medium"
    assert selection.adaptive_difficulty(mastery(PROFICIENT), THRESHOLDS, NOW)[0] == "medium"
    level, reason = selection.adaptive_difficulty(mastery(STRONG), THRESHOLDS, NOW)
    assert level == "hard"
    assert "steps up to hard" in reason
    # Thin evidence never steps up, whatever the score.
    thin = mastery(INSUFFICIENT_EVIDENCE, attempts=1, correct=1, distinct_questions=1,
                   estimated_mastery=1.0, confidence=0.2)
    thin_level, thin_reason = selection.adaptive_difficulty(thin, THRESHOLDS, NOW)
    assert thin_level == "easy"
    assert "not enough yet to judge" in thin_reason


def test_every_adaptive_reason_states_counts_rather_than_judgements():
    for category in (LEARNING, DEVELOPING, PROFICIENT, STRONG, INSUFFICIENT_EVIDENCE):
        _, reason = selection.adaptive_difficulty(mastery(category), THRESHOLDS, NOW)
        assert "answers correct across" in reason, category
        assert "difficult" not in reason and "important" not in reason, category


def test_a_named_difficulty_is_taken_at_its_word():
    level, reason = selection.resolve_difficulty("hard", mastery(LEARNING), THRESHOLDS,
                                                 NOW)
    assert level == "hard"
    assert reason == "You asked for hard questions."


# --- Modes choose topics from recorded facts ------------------------------------------

def topic(position, title, unit_id=None):
    return SimpleNamespace(id=uuid4(), title=title, position=position,
                           syllabus_unit_id=unit_id, description=None,
                           unit=SimpleNamespace(title="Unit I") if unit_id else None)


def test_weak_topics_never_include_a_topic_with_no_evidence():
    weak, solid, untouched = topic(0, "Joins"), topic(1, "Keys"), topic(2, "Views")
    by_id = {item.id: item for item in (weak, solid, untouched)}
    rows = {
        weak.id: mastery(LEARNING, estimated_mastery=0.2),
        solid.id: mastery(STRONG, estimated_mastery=0.95,
                          last_attempt_at=NOW - timedelta(hours=1)),
        untouched.id: mastery(NOT_ASSESSED, attempts=0, correct=0, incorrect=0,
                              distinct_questions=0, estimated_mastery=0.0,
                              last_attempt_at=None),
    }
    found = selection.weakest(rows, by_id, THRESHOLDS, NOW)
    titles = [item[0].title for item in found]
    assert "Joins" in titles
    # Not assessed is not weak.
    assert "Views" not in titles
    assert titles[0] == "Joins"
    assert "answers correct across" in found[0][1]


def test_a_topic_due_for_review_is_weak_enough_to_revisit():
    faded = topic(0, "Transactions")
    rows = {faded.id: mastery(STRONG, estimated_mastery=0.95,
                              last_attempt_at=NOW - timedelta(days=400),
                              interval_days=3)}
    found = selection.weakest(rows, {faded.id: faded}, THRESHOLDS, NOW)
    assert [item[0].title for item in found] == ["Transactions"]
    assert "retention has fallen" in found[0][1]


def test_mixed_puts_weakness_first_then_checks_then_the_unmeasured():
    weak, solid, untouched = topic(0, "Joins"), topic(1, "Keys"), topic(2, "Views")
    topics = [weak, solid, untouched]
    rows = {
        weak.id: mastery(LEARNING, estimated_mastery=0.2),
        solid.id: mastery(STRONG, estimated_mastery=0.95,
                          last_attempt_at=NOW - timedelta(hours=1)),
    }
    found = selection.mixed(rows, topics, THRESHOLDS, NOW, count=3)
    assert [item[0].title for item in found] == ["Joins", "Keys", "Views"]
    assert "Not assessed yet" in found[2][1]
    assert "stayed" in found[1][1]


def test_the_stored_set_difficulty_never_understates_a_mixed_set():
    chosen = [{"difficulty": "easy"}, {"difficulty": "hard"}, {"difficulty": "medium"}]
    assert selection.exam_difficulty(chosen, "adaptive") == "hard"
    assert selection.exam_difficulty(chosen, "easy") == "easy"
    assert selection.exam_difficulty([{"difficulty": "easy"}], "adaptive") == "easy"


def test_an_unknown_mode_is_refused(monkeypatch):
    monkeypatch.setattr(selection, "active_version", lambda db, course_id: None)
    monkeypatch.setattr(selection, "course_topics", lambda *_: [topic(0, "Joins")])
    monkeypatch.setattr(selection, "mastery_rows", lambda *_: {})
    with pytest.raises(HTTPException) as refused:
        selection.selection(Mock(), SimpleNamespace(id=uuid4()), uuid4(),
                            mode="telepathy", topic_ids=[], unit_id=None, count=5,
                            now=NOW)
    assert refused.value.status_code == 422


def test_weak_mode_says_so_when_there_is_no_evidence_to_go_on(monkeypatch):
    monkeypatch.setattr(selection, "active_version", lambda db, course_id: None)
    monkeypatch.setattr(selection, "course_topics", lambda *_: [topic(0, "Joins")])
    monkeypatch.setattr(selection, "mastery_rows", lambda *_: {})
    with pytest.raises(HTTPException) as refused:
        selection.selection(Mock(), SimpleNamespace(id=uuid4()), uuid4(),
                            mode="weak_topics", topic_ids=[], unit_id=None, count=5,
                            now=NOW)
    assert refused.value.status_code == 422
    assert "Nothing reads as weak yet" in refused.value.detail


def test_a_course_with_no_syllabus_cannot_be_practised(monkeypatch):
    monkeypatch.setattr(selection, "active_version", lambda db, course_id: None)
    monkeypatch.setattr(selection, "course_topics", lambda *_: [])
    with pytest.raises(HTTPException) as refused:
        selection.selection(Mock(), SimpleNamespace(id=uuid4()), uuid4(),
                            mode="mixed", topic_ids=[], unit_id=None, count=5, now=NOW)
    assert refused.value.status_code == 422


# --- A generated question is refused unless it can be marked --------------------------

def base(kind, **changes):
    return {"topic_id": str(uuid4()), "kind": kind, "prompt": "Which one?",
            "explanation": "Because.", "options": [], **changes}


def test_a_generated_question_must_carry_its_own_marking_scheme():
    for payload in (
        base("single_choice", options=["A", "B", "C", "D"]),          # no correct_index
        base("multiple_select", options=["A", "B"], correct_indexes=[]),
        base("multiple_select", options=["A", "B"], correct_indexes=[0, 0]),
        base("true_false", options=["True", "False"]),                 # no correct_index
        base("numeric"),                                               # no value
        base("fill_blank"),                                            # nothing accepted
        base("short_answer"),                                          # no model answer
        base("short_answer", model_answer="A sentence."),               # no rubric
        base("single_choice", options=["A", "B"], correct_index=5),     # out of range
    ):
        with pytest.raises(ValidationError):
            GeneratedExam.model_validate({"questions": [payload]})


def test_a_well_formed_question_of_each_kind_is_accepted():
    for payload in (
        base("single_choice", options=["A", "B", "C", "D"], correct_index=2),
        base("multiple_select", options=["A", "B", "C"], correct_indexes=[0, 2]),
        base("true_false", options=["True", "False"], correct_index=0),
        base("numeric", correct_value=3.14, tolerance=0.01),
        base("fill_blank", accepted=["answer"]),
        base("short_answer", model_answer="A sentence.", rubric_points=["a point"]),
        base("long_answer", model_answer="A sentence.", rubric_points=["a point"]),
    ):
        parsed = GeneratedExam.model_validate({"questions": [payload]})
        assert parsed.questions[0].kind == payload["kind"]


def test_option_notes_must_name_options_that_exist():
    with pytest.raises(ValidationError):
        GeneratedExam.model_validate({"questions": [base(
            "single_choice", options=["A", "B"], correct_index=0,
            option_notes={"7": "No such option"})]})
    ok = GeneratedExam.model_validate({"questions": [base(
        "single_choice", options=["A", "B"], correct_index=0,
        option_notes={"1": "B confuses two ideas."})]})
    assert ok.questions[0].option_notes == {"1": "B confuses two ideas."}


def test_a_wrong_choice_is_explained_from_the_question_s_own_note():
    question = {"kind": "single_choice", "options": ["A", "B", "C", "D"],
                "correct_index": 0, "explanation": "",
                "option_notes": {"1": "B describes a different normal form."},
                "related_concept": "Normal forms"}
    entry = graded(question, ExamAnswer(choice=1))
    assert entry["why_wrong"] == ("You chose “B”. B describes a different normal form.")
    assert entry["related_concept"] == "Normal forms"
    # With no note, it still says what they picked rather than inventing a reason.
    plain = graded({**question, "option_notes": {}}, ExamAnswer(choice=2))
    assert "You chose “C”" in plain["why_wrong"]


def test_every_kind_is_either_marked_or_openly_not():
    from app.services.practice_grading import QUESTION_KINDS

    assert set(QUESTION_KINDS) == set(AUTO_GRADED_KINDS) | set(OPEN_RESPONSE_KINDS)
    assert not set(AUTO_GRADED_KINDS) & set(OPEN_RESPONSE_KINDS)
    for kind in AUTO_GRADED_KINDS:
        assert grade_answer({"kind": kind}, ExamAnswer(), "easy")["graded"] is True
    for kind in OPEN_RESPONSE_KINDS:
        assert grade_answer({"kind": kind}, ExamAnswer(), "easy")["graded"] is False


def test_self_rating_is_refused_on_a_marked_question(monkeypatch):
    from app.schemas.practice_exam import SelfRating

    exam = SimpleNamespace(id=uuid4(), course_id=uuid4(), result={"feedback": [
        {"kind": "single_choice", "graded": True, "correct": True},
    ]})
    db = Mock()
    service = practice.PracticeExamService(db, SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(service, "get_exam", lambda *a, **k: exam)
    with pytest.raises(HTTPException) as refused:
        service.rate_response(exam.id, SelfRating(question_index=0, self_rating=3))
    assert refused.value.status_code == 422


def test_self_rating_is_recorded_without_changing_the_score(monkeypatch):
    from app.schemas.practice_exam import SelfRating

    exam = SimpleNamespace(id=uuid4(), course_id=uuid4(), result={
        "score": 1, "total": 1, "feedback": [
            {"kind": "single_choice", "graded": True, "correct": True},
            {"kind": "short_answer", "graded": False, "correct": None, "text": "words"},
        ]})
    db = Mock()
    service = practice.PracticeExamService(db, SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(service, "get_exam", lambda *a, **k: exam)
    updated = service.rate_response(exam.id, SelfRating(question_index=1, self_rating=4))
    assert updated.result["feedback"][1]["self_rating"] == 4
    # The student's own read never becomes a mark.
    assert updated.result["score"] == 1
    assert updated.result["feedback"][1]["correct"] is None
