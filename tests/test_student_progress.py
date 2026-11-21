"""Mastery is earned by the student, never inherited from lecture coverage."""
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.services import student_progress_service as progress
from app.services import syllabus_continuity_service as continuity
from app.services.student_progress_service import (
    DEVELOPING, MASTERED, STRUGGLING, UNASSESSED, empty_signals, mastery_level,
    priority_score, revision_reasons, suggested_actions,
)


def signals(**values):
    return {**empty_signals(), **values}


def test_mastery_needs_the_student_s_own_evidence():
    assert mastery_level(signals()) == (UNASSESSED, None)
    assert mastery_level(signals(answered=2, correct=2)) == (DEVELOPING, 1.0)
    assert mastery_level(signals(answered=5, correct=5)) == (MASTERED, 1.0)
    assert mastery_level(signals(answered=4, correct=3, reviews=1, successful_recalls=1)) == (MASTERED, 0.8)
    assert mastery_level(signals(answered=4, correct=3)) == (DEVELOPING, 0.75)
    assert mastery_level(signals(answered=4, correct=1)) == (STRUGGLING, 0.25)
    assert mastery_level(signals(reviews=4, successful_recalls=1)) == (STRUGGLING, 0.25)


def coverage_report(statuses, needs_review=False):
    unit_id = uuid4()
    topics = [
        {"id": uuid4(), "title": title, "number": None, "parent_id": None,
         "status": status, "needs_review": needs_review, "history": []}
        for title, status in statuses
    ]
    stats = {"total_topics": len(topics), "covered": sum(t["status"] == "covered" for t in topics),
             "partially_covered": sum(t["status"] == "partially_covered" for t in topics),
             "mentioned": sum(t["status"] == "mentioned" for t in topics),
             "not_covered": sum(t["status"] == "not_covered" for t in topics),
             "coverage_percentage": 0.0}
    return {**stats, "units": [{"id": unit_id, "title": "Databases", **stats, "topics": topics}],
            "lectures": []}


def test_covered_topic_without_practice_is_unassessed(monkeypatch):
    report = coverage_report([("Transactions", "covered"), ("Locking", "partially_covered")])
    taught, partial = (topic["id"] for topic in report["units"][0]["topics"])
    monkeypatch.setattr(progress, "course_progress", lambda *_: report)
    monkeypatch.setattr(progress, "topic_signals", lambda *_: {
        partial: signals(answered=4, correct=1, incorrect=3),
    })
    result = progress.student_progress(Mock(), SimpleNamespace(id=uuid4()), uuid4(), uuid4())
    rows = {topic["title"]: topic for topic in result["units"][0]["topics"]}
    assert rows["Transactions"]["coverage_status"] == "covered"
    assert rows["Transactions"]["taught"] is True
    assert rows["Transactions"]["mastery_level"] == UNASSESSED
    assert rows["Locking"]["mastery_level"] == STRUGGLING
    # The two metrics are reported apart and never merged into one number.
    assert result["teaching"]["covered"] == 1
    assert result["mastery"] == {
        "total_topics": 2, "mastered": 0, "developing": 0, "struggling": 1, "unassessed": 1,
        "assessed_topics": 1, "quiz_accuracy": 25.0, "recall_accuracy": None,
        "answered": 4, "reviews": 0,
    }
    assert set(result["units"][0]) == {"id", "title", "teaching", "mastery", "topics"}
    assert rows["Transactions"]["topic_id"] == taught


def test_revision_orders_weak_taught_topics_and_defers_untaught(monkeypatch):
    unit = uuid4()
    weak, unpractised, untaught, mastered = (uuid4() for _ in range(4))

    def topic(topic_id, title, status, **values):
        base = {"topic_id": topic_id, "title": title, "number": None, "parent_id": None,
                "coverage_status": status, "taught": status in ("covered", "partially_covered"),
                "coverage_needs_review": False, "mastery_level": UNASSESSED,
                "mastery_score": None, "includes_superseded_work": False,
                **{key: 0 for key in progress.SIGNAL_KEYS}}
        return {**base, **values}

    monkeypatch.setattr(progress, "student_progress", lambda *_: {
        "teaching": {}, "mastery": {},
        "units": [{"id": unit, "title": "Databases", "topics": [
            topic(weak, "Normalization", "partially_covered", mastery_level=STRUGGLING,
                  mastery_score=0.2, answered=5, correct=1, incorrect=4, overdue_cards=2,
                  cards=3, paper_questions=4, lapses=1),
            topic(unpractised, "Indexing", "covered"),
            topic(untaught, "Sharding", "not_covered"),
            topic(mastered, "Transactions", "covered", mastery_level=MASTERED,
                  mastery_score=1.0, answered=5, correct=5),
        ]}],
    })
    monkeypatch.setattr(progress, "next_deadline", lambda *_: None)
    plan = progress.revision_plan(Mock(), SimpleNamespace(id=uuid4()), uuid4(), uuid4())
    assert [item["title"] for item in plan["recommendations"]] == ["Normalization", "Indexing"]
    assert [item["title"] for item in plan["waiting_for_lecture"]] == ["Sharding"]
    first = plan["recommendations"][0]
    assert first["priority"] > plan["recommendations"][1]["priority"]
    assert "4 practice questions answered incorrectly" in first["reasons"]
    assert "4 questions in your uploaded papers" in first["reasons"]
    assert "Lectures covered only part of this topic" in first["reasons"]
    assert set(first["suggested_actions"]) == {"practice_quiz", "flashcards", "past_papers", "review_notes"}
    assert plan["recommendations"][1]["reasons"] == ["Taught in lectures but not practised yet"]
    # A topic the student has already mastered is not offered for revision.
    assert mastered not in {item["topic_id"] for item in plan["recommendations"]}


def test_a_near_deadline_raises_priority():
    topic = {**{key: 0 for key in progress.SIGNAL_KEYS}, "mastery_level": STRUGGLING,
             "taught": True, "coverage_status": "covered", "coverage_needs_review": False}
    assert priority_score(topic, None) == 40.0
    assert priority_score(topic, 30) == 40.0
    assert priority_score(topic, 14) == 40.0
    assert priority_score(topic, 7) == 50.0
    assert priority_score(topic, 0) == 60.0


def test_reasons_and_actions_only_state_observed_facts():
    topic = {**{key: 0 for key in progress.SIGNAL_KEYS}, "mastery_level": MASTERED,
             "taught": True, "coverage_status": "covered", "coverage_needs_review": False,
             "includes_superseded_work": True, "overdue_cards": 1, "cards": 2}
    reasons = revision_reasons(topic)
    assert reasons == ["1 flashcard due for review",
                       "Includes practice recorded against an earlier syllabus version"]
    assert suggested_actions(topic) == ["flashcards"]


def test_signals_follow_work_from_a_superseded_version(monkeypatch):
    old, new = uuid4(), uuid4()

    class Stub:
        def __init__(self, *_):
            pass

        def resolve(self, topic_id):
            if topic_id == old:
                return continuity.SUPERSEDED, new
            if topic_id == new:
                return continuity.CURRENT, new
            return continuity.RETIRED, None

    monkeypatch.setattr(progress, "TopicContinuity", Stub)
    db = Mock()
    db.execute.side_effect = [
        [([{"topic_id": str(old)}, {"topic_id": str(uuid4())}],
          {"feedback": [{"choice": 1, "correct": False}, {"choice": 0, "correct": True}]})],
        [(old, datetime.now(UTC) - timedelta(days=1)), (new, datetime.now(UTC) + timedelta(days=2))],
        [(old, 1), (new, 4)],
    ]
    db.scalars.side_effect = [[[{"topic_id": str(new)}, {"topic_id": None}]]]
    found = progress.topic_signals(db, uuid4(), uuid4(), uuid4())
    assert set(found) == {new}
    item = found[new]
    assert (item["answered"], item["incorrect"]) == (1, 1)
    assert (item["cards"], item["overdue_cards"]) == (2, 1)
    assert (item["reviews"], item["successful_recalls"], item["lapses"]) == (2, 1, 1)
    assert item["paper_questions"] == 1
    assert item["includes_superseded"] is True


def test_planner_priorities_skip_mastered_topics(monkeypatch):
    weak, moderate, strong = uuid4(), uuid4(), uuid4()
    monkeypatch.setattr(progress, "topic_signals", lambda *_: {
        moderate: signals(answered=4, correct=3, incorrect=1),
        weak: signals(answered=4, correct=1, incorrect=3, paper_questions=2),
        strong: signals(answered=5, correct=5),
    })
    monkeypatch.setattr("app.services.syllabus_alignment_service.active_version", lambda *_: uuid4())
    assert progress.revision_topic_priorities(Mock(), uuid4(), uuid4()) == [weak, moderate]


# Days remaining is measured against the UTC date, which is what the service uses.
# Reading the local date here would disagree with it for the hours of the day when the
# two differ, which is a flake rather than a finding.
@pytest.mark.parametrize("offset,expected", [(None, None), (3, 3)])
def test_next_deadline_reports_days_remaining(offset, expected):
    deadline = (datetime.now(UTC).date() + timedelta(days=offset)
                if offset is not None else None)
    db = Mock()
    row = (uuid4(), "Mid-term", "exam", deadline) if deadline else None
    db.execute.return_value.first.return_value = row
    found = progress.next_deadline(db, uuid4(), uuid4())
    assert (found["days_remaining"] if found else None) == expected
