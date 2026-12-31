"""Onboarding and product analytics: what is kept, and what is never kept."""
import os
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.core.constants import UserRole
from app.services import product_analytics as analytics


def test_ids_in_a_path_become_a_pattern():
    course, lecture = uuid4(), uuid4()
    assert analytics.route_pattern(
        f"/teach/courses/{course}/lectures/{lecture}?tab=notes#x") == \
        "/teach/courses/:id/lectures/:id"
    assert analytics.route_pattern("/workspace/notes/12345") == "/workspace/notes/:id"
    assert analytics.route_pattern("https://evil.example/x") is None
    assert analytics.route_pattern("/reset-password/eyJhbGciOiJIUzI1NiJ9abcdef") == \
        "/reset-password/:id"


def test_properties_outside_the_list_are_dropped():
    assert analytics.clean_properties("error_shown", {"kind": "network"}) == {"kind": "network"}
    assert analytics.clean_properties("error_shown", {"kind": "Your password is wrong"}) == {}
    assert analytics.clean_properties("feature_used", {"feature": "tutor_voice",
                                                       "email": "a@b.c"}) == {
        "feature": "tutor_voice"}
    assert analytics.clean_properties("feature_used", {"feature": "free text here"}) == {}
    assert analytics.clean_properties("page_view", {"title": "Anything"}) == {}


def test_the_actor_is_stable_and_is_not_the_id():
    user_id = uuid4()
    assert analytics.actor_for(user_id) == analytics.actor_for(user_id)
    assert str(user_id).replace("-", "")[:16] not in analytics.actor_for(user_id)
    assert analytics.actor_for(user_id) != analytics.actor_for(uuid4())


def test_unknown_events_are_not_stored_and_the_budget_holds(monkeypatch):
    from app.core.shared_state import MemoryWindows

    monkeypatch.setattr(analytics.shared_state, "windows", MemoryWindows())
    monkeypatch.setattr(analytics, "EVENTS_PER_WINDOW", 3)
    monkeypatch.setattr(analytics, "_institution_of", lambda db, user: None)
    db = Mock()
    user = SimpleNamespace(id=uuid4(), role=UserRole.TEACHER)
    kept = analytics.record_events(db, user, [
        {"name": "drop_table"}, {"name": "page_view", "path": "/teach"},
        {"name": "page_view", "path": "/teach/courses"},
    ])
    assert kept == 2
    stored = [call.args[0] for call in db.add.call_args_list]
    assert {event.name for event in stored} == {"page_view"}
    assert all(event.actor != str(user.id) for event in stored)
    assert analytics.record_events(db, user, [{"name": "page_view"}] * 5) == 1


def test_nothing_is_recorded_when_analytics_are_off(monkeypatch):
    monkeypatch.setattr(analytics.settings, "ANALYTICS_ENABLED", False)
    db = Mock()
    assert analytics.record_events(db, SimpleNamespace(id=uuid4(), role=UserRole.STUDENT),
                                   [{"name": "page_view"}]) == 0
    db.add.assert_not_called()


def test_platform_analytics_are_refused_to_a_teacher():
    from fastapi import HTTPException

    from app.api.v1.product_analytics import get_summary

    with pytest.raises(HTTPException) as refused:
        get_summary("30", None, Mock(), SimpleNamespace(id=uuid4(), role=UserRole.TEACHER))
    assert refused.value.status_code == 403


def test_another_institutions_analytics_read_as_not_found():
    from fastapi import HTTPException

    from app.api.v1.product_analytics import get_summary

    db = Mock()
    db.scalar.return_value = None
    with pytest.raises(HTTPException) as refused:
        get_summary("30", uuid4(), db, SimpleNamespace(id=uuid4(), role=UserRole.TEACHER))
    assert refused.value.status_code == 404


@pytest.mark.skipif(os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1",
                    reason="Requires an already migrated disposable PostgreSQL database")
def test_onboarding_and_funnels_follow_what_people_did():
    from sqlalchemy.orm import Session

    from app.database.database import engine
    from app.models.course import Course
    from app.models.user import User

    unique = uuid4().hex
    with engine.connect() as conn, conn.begin():
        with Session(bind=conn, join_transaction_mode="create_savepoint",
                     expire_on_commit=False) as db:
            teacher = User(email=f"pa-t-{unique}@example.invalid", full_name="T",
                           password_hash="unused", role=UserRole.TEACHER)
            student = User(email=f"pa-s-{unique}@example.invalid", full_name="S",
                           password_hash="unused", role=UserRole.STUDENT)
            db.add_all([teacher, student])
            db.flush()

            fresh = analytics.onboarding(db, teacher)
            assert fresh["role"] == "teacher" and fresh["completed"] == 0

            course = Course(name="Signals", code=f"PA{unique[:8]}", teacher_id=teacher.id)
            course.students.append(student)
            db.add(course)
            db.flush()

            teacher_now = {s["key"]: s["done"] for s in analytics.onboarding(db, teacher)["steps"]}
            assert teacher_now["create_course"] and teacher_now["invite_students"]
            assert not teacher_now["first_lecture"]
            student_now = analytics.onboarding(db, student)
            assert student_now["role"] == "student"
            assert student_now["steps"][0]["done"]

            analytics.record_events(db, teacher, [{"name": "page_view",
                                                   "path": f"/teach/courses/{course.id}"}])
            report = analytics.summary(db, 30)
            assert {"path": "/teach/courses/:id", "views": 1, "people": 1} in report["top_pages"]
            teacher_funnel = dict((s["stage"], s["people"]) for s in report["funnels"]["teacher"])
            assert teacher_funnel["Created a course"] >= 1
            assert teacher_funnel["Has a student"] >= 1
            assert report["active_people"]["day"] >= 1
            conn.rollback()
