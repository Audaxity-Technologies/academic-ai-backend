from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.study_plan import GoalCreate, GoalReplan, SessionUpdate
from app.services import study_plan_service as planner
from app.services.study_plan_service import StudyPlanService, allocate_sessions


def test_prioritizes_repeated_misses_and_works_around_existing_bookings():
    day = date(2026, 11, 9)
    targets = [{"id": "new", "title": "New topic"}, {"id": "miss", "title": "Practice mistakes"}]
    slots, overflow = allocate_sessions(
        targets, day, day + timedelta(days=1), 30, 25,
        completed={}, booked={day: 20}, priorities={"miss"},
    )
    assert [(item["topic_id"], item["study_date"], item["minutes"]) for item in slots] == [
        ("miss", day, 10), ("miss", day + timedelta(days=1), 15),
        ("new", day + timedelta(days=1), 15),
    ]
    assert overflow == 10


def test_completed_minutes_are_never_planned_twice():
    day = date(2026, 11, 9)
    targets = [{"id": None, "title": "Assignment"}]
    slots, overflow = allocate_sessions(targets, day, day, 10, 20,
                                        completed={None: 15}, booked={}, priorities=set())
    assert len(slots) == 1 and slots[0]["minutes"] == 5
    assert overflow == 0


def test_fully_booked_deadline_can_leave_all_work_unscheduled():
    day = date.max
    slots, overflow = allocate_sessions([{"id": None, "title": "Study"}], day, day, 20, 30,
                                        completed={}, booked={day: 20}, priorities=set())
    assert slots == [] and overflow == 30


def test_schedule_validation():
    today = date(2026, 11, 9)
    with pytest.raises(ValidationError):
        GoalReplan(start_date=today, deadline=today - timedelta(days=1), daily_minutes=30)
    with pytest.raises(ValidationError):
        GoalReplan(start_date=today, deadline=today + timedelta(days=181), daily_minutes=30)
    topic = uuid4()
    with pytest.raises(ValidationError):
        GoalCreate(course_id=uuid4(), title="Exam", kind="exam", topic_ids=[topic, topic],
                   start_date=today, deadline=today, minutes_per_item=30, daily_minutes=45)
    with pytest.raises(ValidationError):
        SessionUpdate(completed="true")



def test_retargeting_moves_superseded_targets_and_keeps_completed_minutes(monkeypatch):
    old, new, kept = uuid4(), uuid4(), uuid4()
    goal = SimpleNamespace(id=uuid4(), course_id=uuid4(), targets=[
        {"id": str(old), "title": "Normalisation"}, {"id": str(kept), "title": "Locking"},
        {"id": None, "title": "Revision"},
    ])
    db = Mock()
    db.execute.return_value.all.return_value = [(new, "Normalization"), (kept, "Locking")]
    service = StudyPlanService(db, SimpleNamespace(id=uuid4()))
    service.continuity = Mock(return_value=SimpleNamespace(resolve=lambda topic_id: {
        old: ("superseded", new), kept: ("current", kept), None: ("manual", None),
    }[topic_id]))
    mapping = service.retarget(goal)
    assert goal.targets == [
        {"id": str(new), "title": "Normalization"},
        {"id": str(kept), "title": "Locking"},
        {"id": None, "title": "Revision"},
    ]
    assert mapping == {str(old): str(new)}

    # Minutes already studied against the old UUID still count towards the new topic.
    service.lock_calendar = Mock()
    service.get_goal = Mock(return_value=goal)
    goal.deadline = date(2026, 11, 20)
    goal.daily_minutes = 60
    goal.minutes_per_item = 30
    db.execute.return_value.all.return_value = []
    captured = {}

    def allocate(targets, start, deadline, daily, per_item, completed, booked, priorities):
        captured["completed"] = completed
        return [], 0

    monkeypatch.setattr(planner, "allocate_sessions", allocate)
    monkeypatch.setattr(planner, "revision_topic_priorities", lambda *_: [])
    service.save_schedule(goal, date(2026, 11, 10), [SimpleNamespace(
        status="completed", topic_id=old, minutes=25, title="Normalisation",
        study_date=date(2026, 11, 9),
    )])
    assert captured["completed"][str(new)] == 25


def test_describe_targets_reports_standing_without_changing_it():
    old, new = uuid4(), uuid4()
    goal = SimpleNamespace(id=uuid4(), course_id=uuid4(),
                           targets=[{"id": str(old), "title": "Normalisation"}])
    db = Mock()
    db.execute.return_value.all.return_value = [(new, "Normalization")]
    service = StudyPlanService(db, SimpleNamespace(id=uuid4()))
    service.continuity = Mock(return_value=SimpleNamespace(
        resolve=lambda topic_id: ("superseded", new),
    ))
    service.describe_targets(goal)
    assert goal.targets == [{"id": str(old), "title": "Normalisation"}]
    assert goal.superseded_targets == 1
    assert goal.topic_targets == [{
        "topic_id": old, "title": "Normalisation", "status": "superseded",
        "current_topic_id": new, "current_title": "Normalization",
    }]
