"""Understanding is earned by the student, in evidence, and never claimed beyond it."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.models.topic_mastery import (
    DEVELOPING, INSUFFICIENT_EVIDENCE, LEARNING, NOT_ASSESSED, PROFICIENT, STRONG,
    TopicMastery,
)
from app.services import mastery_report_service as report
from app.services import topic_mastery_service as mastery
from app.services.question_mapping_service import Attempt, difficulty_weight
from app.services.topic_mastery_service import (
    MasteryThresholds, category_for, estimated_retention, evaluate, sm2_rating,
)

NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)
THRESHOLDS = MasteryThresholds()


def attempt(correct=True, difficulty="medium", days_ago=0, index=0, source=None):
    return Attempt(
        topic_id=uuid4(), correct=correct, difficulty=difficulty,
        answered_at=NOW - timedelta(days=days_ago), source_kind="practice_exam",
        source_id=source or uuid4(), question_index=index,
    )


def series(outcomes, difficulty="medium", days_ago=0):
    """One attempt per outcome, each a distinct question, oldest first."""
    source = uuid4()
    return [attempt(correct=value, difficulty=difficulty, days_ago=days_ago,
                    index=index, source=source)
            for index, value in enumerate(outcomes)]


# --- What the evidence does and does not support ---------------------------------------

def test_a_topic_nobody_asked_about_is_not_assessed():
    state = evaluate([], NOW, THRESHOLDS)
    assert state["category"] == NOT_ASSESSED
    assert state["attempts"] == 0
    assert state["estimated_mastery"] == 0.0
    assert state["demonstrated_at"] is None
    # Not assessed explains itself rather than reading as a failure.
    assert "nothing is claimed" in state["evidence"]["explanation"][0]


def test_one_correct_easy_question_is_not_proficiency():
    state = evaluate(series([True], difficulty="easy"), NOW, THRESHOLDS)
    assert state["category"] == INSUFFICIENT_EVIDENCE
    assert state["estimated_mastery"] == 1.0
    assert state["confidence"] == pytest.approx(0.2)
    # Nothing is remembered as demonstrated on evidence this thin.
    assert state["demonstrated_mastery"] == 0.0


def test_categories_follow_the_configured_thresholds():
    assert category_for(0.3, 5, 1.0, THRESHOLDS) == LEARNING
    assert category_for(0.6, 5, 1.0, THRESHOLDS) == DEVELOPING
    assert category_for(0.8, 5, 1.0, THRESHOLDS) == PROFICIENT
    assert category_for(0.95, 5, 1.0, THRESHOLDS) == STRONG
    # A high score on thin evidence is proficient, never strong.
    assert category_for(0.95, 2, 0.4, THRESHOLDS) == PROFICIENT
    assert category_for(0.95, 1, 0.2, THRESHOLDS) == INSUFFICIENT_EVIDENCE
    assert category_for(0.1, 0, 0.0, THRESHOLDS) == NOT_ASSESSED


def test_thresholds_are_configurable():
    strict = MasteryThresholds(min_distinct_questions=4, strong_at=0.99,
                               confidence_questions=10)
    assert category_for(0.95, 3, 1.0, strict) == INSUFFICIENT_EVIDENCE
    assert category_for(0.95, 6, 1.0, strict) == PROFICIENT
    state = evaluate(series([True, True, True]), NOW, strict)
    assert state["category"] == INSUFFICIENT_EVIDENCE
    assert state["confidence"] == pytest.approx(0.3)


def test_confidence_counts_distinct_questions_not_repeats():
    source = uuid4()
    repeated = [attempt(correct=True, index=0, source=source, days_ago=days)
                for days in (4, 3, 2, 1, 0)]
    state = evaluate(repeated, NOW, THRESHOLDS)
    assert state["attempts"] == 5
    assert state["distinct_questions"] == 1
    assert state["confidence"] == pytest.approx(0.2)
    assert state["category"] == INSUFFICIENT_EVIDENCE


def test_difficulty_changes_what_an_answer_is_worth():
    assert difficulty_weight("hard") > difficulty_weight("medium") > difficulty_weight("easy")
    easy_wrong_hard_right = evaluate(
        [attempt(False, "easy", index=0), attempt(True, "hard", index=1)], NOW, THRESHOLDS)
    hard_wrong_easy_right = evaluate(
        [attempt(False, "hard", index=0), attempt(True, "easy", index=1)], NOW, THRESHOLDS)
    assert easy_wrong_hard_right["estimated_mastery"] > 0.5
    assert hard_wrong_easy_right["estimated_mastery"] < 0.5
    assert (easy_wrong_hard_right["evidence"]["by_difficulty"]["hard"]
            == {"attempts": 1, "correct": 1})


def test_recent_evidence_outweighs_old_evidence_without_erasing_it():
    old_right_new_wrong = evaluate(
        [attempt(True, days_ago=90, index=0), attempt(False, days_ago=0, index=1)],
        NOW, THRESHOLDS)
    old_wrong_new_right = evaluate(
        [attempt(False, days_ago=90, index=0), attempt(True, days_ago=0, index=1)],
        NOW, THRESHOLDS)
    assert old_right_new_wrong["estimated_mastery"] < 0.5
    assert old_wrong_new_right["estimated_mastery"] > 0.5
    # The floor keeps old answers counting for something.
    assert 0 < old_right_new_wrong["estimated_mastery"]
    assert mastery.recency_weight(10_000, THRESHOLDS) == THRESHOLDS.recency_floor


def test_evaluation_is_deterministic():
    attempts = series([True, False, True, True])
    assert evaluate(attempts, NOW, THRESHOLDS) == evaluate(attempts, NOW, THRESHOLDS)


def test_the_explanation_states_only_counted_facts():
    state = evaluate(series([True, False, True]), NOW, THRESHOLDS)
    lines = state["evidence"]["explanation"]
    assert lines[0] == "2 of 3 answered questions correct, across 3 distinct questions."
    assert any("medium questions correct" in line for line in lines)
    assert any("Confidence 60%" in line for line in lines)
    assert not any("difficult" in line or "important" in line for line in lines)


# --- History, retention and scheduling are three different numbers ---------------------

def test_a_decaying_estimate_never_rewrites_what_was_demonstrated():
    attempts = series([True, True, True, True], days_ago=200)
    state = evaluate(attempts, NOW, THRESHOLDS)
    assert state["demonstrated_mastery"] == 1.0
    row = TopicMastery(**{key: state[key] for key in (
        "attempts", "correct", "incorrect", "distinct_questions", "estimated_mastery",
        "confidence", "category", "demonstrated_mastery", "demonstrated_at",
        "last_attempt_at", "interval_days", "ease", "repetitions")})
    retention = estimated_retention(row, NOW)
    assert retention < state["demonstrated_mastery"]
    # Reading it again does not move the historical number.
    assert row.demonstrated_mastery == 1.0
    assert estimated_retention(row, NOW) == retention


def test_retention_is_full_right_after_the_attempt_and_falls_later():
    state = evaluate(series([True, True, True]), NOW, THRESHOLDS)
    row = TopicMastery(attempts=3, demonstrated_mastery=state["demonstrated_mastery"],
                       last_attempt_at=NOW, interval_days=state["interval_days"])
    assert estimated_retention(row, NOW) == pytest.approx(state["demonstrated_mastery"])
    later = estimated_retention(row, NOW + timedelta(days=60))
    assert later < estimated_retention(row, NOW + timedelta(days=5))
    assert later >= 0


def test_next_review_comes_from_the_existing_sm2_scheduler():
    assert sm2_rating(attempt(True, "hard")) == 5
    assert sm2_rating(attempt(True, "easy")) == 3
    assert sm2_rating(attempt(False, "easy")) == 1
    assert sm2_rating(attempt(False, "hard")) == 2
    state = evaluate(series([True, True, True]), NOW, THRESHOLDS)
    assert state["repetitions"] == 3
    assert state["next_review_at"] == state["last_attempt_at"] + timedelta(
        days=state["interval_days"])
    lapsed = evaluate(series([True, True, False]), NOW, THRESHOLDS)
    assert lapsed["repetitions"] == 0
    assert lapsed["interval_days"] == 1


# --- Coverage and mastery stay apart ---------------------------------------------------

def coverage_report(statuses):
    unit_id = uuid4()
    topics = [{"id": uuid4(), "title": title, "number": None, "parent_id": None,
               "status": status, "needs_review": False, "history": []}
              for title, status in statuses]
    stats = {"total_topics": len(topics),
             "covered": sum(item["status"] == "covered" for item in topics),
             "partially_covered": sum(item["status"] == "partially_covered"
                                      for item in topics),
             "mentioned": 0, "not_covered": 0, "coverage_percentage": 100.0}
    return {**stats, "units": [{"id": unit_id, "title": "Databases", **stats,
                                "topics": topics}], "lectures": []}


def test_a_fully_taught_course_reports_no_mastery(monkeypatch):
    taught = coverage_report([("Transactions", "covered"), ("Locking", "covered")])
    monkeypatch.setattr(report, "course_progress", lambda *_: taught)
    monkeypatch.setattr(report, "recompute_course_mastery",
                        lambda *args, **kwargs: {"unattributed_attempts": 0})
    monkeypatch.setattr(report, "mastery_rows", lambda *_: {})
    monkeypatch.setattr(report, "student_mapping_coverage", lambda *_: {
        "answered_questions": 0, "mapped_questions": 0, "unmapped_questions": 0})
    result = report.mastery_overview(Mock(), SimpleNamespace(id=uuid4()), uuid4(), uuid4())
    assert result["teaching"]["coverage_percentage"] == 100.0
    assert result["mastery"]["assessed_topics"] == 0
    assert result["mastery"]["categories"]["not_assessed"] == 2
    assert result["mastery"]["average_estimated_mastery"] is None
    for topic in result["units"][0]["topics"]:
        assert topic["taught"] is True
        assert topic["category"] == NOT_ASSESSED
        assert topic["estimated_mastery"] is None
    # The two live in separate blocks; neither response field mixes them.
    assert set(result["units"][0]) == {"unit_id", "title", "teaching", "mastery", "topics"}


def test_unassessed_is_never_ranked_above_demonstrated_weakness():
    weak = {"category": LEARNING, "taught": True, "attempts": 6, "incorrect": 4,
            "confidence": 1.0, "estimated_retention": 0.9, "due_for_review": False,
            "coverage_status": "covered"}
    untouched = {"category": NOT_ASSESSED, "taught": True, "attempts": 0, "incorrect": 0,
                 "confidence": 0.0, "estimated_retention": None, "due_for_review": False,
                 "coverage_status": "covered"}
    assert report.priority_of(weak, THRESHOLDS) > report.priority_of(untouched, THRESHOLDS)
    never_taught = {**untouched, "taught": False, "coverage_status": "not_covered"}
    assert report.priority_of(never_taught, THRESHOLDS) == 0.0


def test_reasons_separate_not_taught_from_not_understood():
    taught_unassessed = {"category": NOT_ASSESSED, "taught": True, "attempts": 0,
                         "correct": 0, "incorrect": 0, "distinct_questions": 0,
                         "confidence": 0.0, "estimated_retention": None,
                         "due_for_review": False, "coverage_status": "covered",
                         "includes_superseded_work": False}
    reasons = report.recommendation_reasons(taught_unassessed, THRESHOLDS)
    assert "Teaching is not evidence of understanding." in reasons[0]
    untaught = report.recommendation_reasons({**taught_unassessed, "taught": False,
                                              "coverage_status": "not_covered"},
                                             THRESHOLDS)
    assert "not answered a question" in untaught[0]


def test_never_knowing_something_well_is_not_the_same_as_forgetting_it():
    """A low demonstrated level must not read as permanently due for review."""
    just_shown = TopicMastery(attempts=6, correct=4, incorrect=2,
                              distinct_questions=5, demonstrated_mastery=0.6,
                              estimated_mastery=0.6, interval_days=6,
                              last_attempt_at=NOW)
    state = mastery.review_state(just_shown, NOW, THRESHOLDS)
    # Demonstrated 60%, which is below the 70% review threshold, yet shown moments ago:
    # nothing has faded, so nothing is due.
    assert state["retained_fraction"] == 1.0
    assert state["estimated_retention"] == pytest.approx(0.6)
    assert state["due_for_review"] is False

    # The same row a long time later has genuinely faded, and now it is due.
    faded = mastery.review_state(just_shown, NOW + timedelta(days=120), THRESHOLDS)
    assert faded["retained_fraction"] < THRESHOLDS.review_retention
    assert faded["due_for_review"] is True
    # And the historical number never moved.
    assert just_shown.demonstrated_mastery == 0.6


def test_a_strong_topic_falls_due_only_once_time_has_passed():
    row = TopicMastery(attempts=8, correct=8, incorrect=0, distinct_questions=6,
                       demonstrated_mastery=1.0, estimated_mastery=1.0,
                       interval_days=6, last_attempt_at=NOW)
    assert mastery.review_state(row, NOW, THRESHOLDS)["due_for_review"] is False
    later = mastery.review_state(row, NOW + timedelta(days=30), THRESHOLDS)
    assert later["due_for_review"] is True
    assert later["estimated_retention"] < 1.0
