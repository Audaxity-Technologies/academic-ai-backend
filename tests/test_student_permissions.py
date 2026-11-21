"""No student route serves an anonymous caller, and none names another student."""
import os
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

if os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1":
    os.environ.setdefault("DATABASE_URL",
                          "postgresql+psycopg://test:test@localhost/audaxity_test_unused")
os.environ["JWT_SECRET_KEY"] = "audaxity-test-only-not-a-real-secret"

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.v1 import student_home
from app.api.v1.notifications import router as notifications
from app.core.constants import UserRole
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.services.course_service import CourseService

STUDENT_ROUTES = [route for route in student_home.router.routes
                  if hasattr(route, "methods")]


@pytest.fixture
def environment(monkeypatch):
    app = FastAPI()
    app.include_router(student_home.router, prefix="/api/v1")
    app.include_router(notifications.router, prefix="/api/v1")
    db = Mock()
    user = SimpleNamespace(id=uuid4(), role=UserRole.STUDENT, full_name="Ada Byron",
                           email="ada@example.invalid", created_at=datetime.now(UTC))
    course = SimpleNamespace(id=uuid4(), teacher_id=uuid4())

    def course_access(self, course_id, current):
        if getattr(current, "enrolled", True) is False:
            raise HTTPException(403, "You do not have access to this course")
        return course

    def teacher_access(self, course_id, current):
        if current.role != UserRole.TEACHER or current.id != course.teacher_id:
            raise HTTPException(403, "You do not have access to this course")
        return course

    monkeypatch.setattr(CourseService, "get_course_for_user", course_access)
    monkeypatch.setattr(CourseService, "get_course", teacher_access)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    return SimpleNamespace(app=app, client=TestClient(app), db=db, user=user,
                           course=course)


def test_no_student_route_takes_a_student_identifier():
    # The only student a request can describe is the one holding the token, so
    # there is no URL to edit to read somebody else's work.
    for route in STUDENT_ROUTES:
        lowered = route.path.casefold()
        assert "{user" not in lowered, route.path
        assert "{student" not in lowered, route.path
        assert "user_id" not in lowered, route.path


def test_every_student_route_requires_a_token():
    app = FastAPI()
    app.include_router(student_home.router, prefix="/api/v1")
    app.include_router(notifications.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: Mock()
    client = TestClient(app)
    sample = uuid4()
    checked = 0
    for route in STUDENT_ROUTES:
        path = (route.path.replace("{context_id}", str(sample))
                .replace("{course_id}", str(sample))
                .replace("{bookmark_id}", str(sample)))
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            response = client.request(method, f"/api/v1{path}", json={})
            # No bearer credentials: HTTPBearer refuses before any handler runs.
            assert response.status_code in (401, 403), (method, path,
                                                        response.status_code)
            checked += 1
    assert checked >= len(STUDENT_ROUTES)
    for path in ("/api/v1/notifications", "/api/v1/notifications/read-all"):
        assert client.get(path).status_code in (401, 403, 405)


def test_the_dashboard_describes_only_the_token_holder(environment, monkeypatch):
    e = environment
    seen = []

    def fake(db, user, **_):
        seen.append(user.id)
        return {
            "generated_at": datetime.now(UTC),
            "student": {"user_id": user.id, "full_name": user.full_name,
                        "role": user.role, "academic_context": None},
            "courses": [],
            "continue_learning": {"notes": [], "practice": None,
                                  "has_history": False},
            "today": {"sessions": [], "planned_minutes": 0, "completed_minutes": 0,
                      "due_flashcards": 0, "due_reviews": 0, "has_plan": False},
            "progress": {"courses": [], "totals": {
                "courses": 0, "assessed_topics": 0, "syllabus_topics": 0,
                "average_estimated_mastery": None, "attempts": 0},
                "has_evidence": False},
            "weak_topics": [], "upcoming": [], "recommendations": [],
            "notifications": {"unread": 0, "latest": []},
        }

    monkeypatch.setattr(student_home, "dashboard", fake)
    body = e.client.get("/api/v1/student/dashboard")
    assert body.status_code == 200
    assert seen == [e.user.id]
    payload = body.json()
    # Nothing measured reports as absent, never as a score of zero.
    assert payload["progress"]["has_evidence"] is False
    assert payload["progress"]["totals"]["average_estimated_mastery"] is None


def test_the_note_library_is_asked_about_the_token_holder(environment, monkeypatch):
    e = environment
    seen = []

    def fake(db, user, **kwargs):
        seen.append((user.id, kwargs.get("course_id")))
        return {"items": [], "total": 0, "limit": 20, "offset": 0,
                "filters": {"course_id": kwargs.get("course_id"), "lecture_id": None,
                            "topic_id": None, "search": None, "bookmarked": False}}

    monkeypatch.setattr(student_home, "note_library", fake)
    assert e.client.get("/api/v1/student/notes").status_code == 200
    assert seen == [(e.user.id, None)]


def test_an_unenrolled_student_is_refused_course_scoped_reads(environment,
                                                              monkeypatch):
    e = environment
    e.user.enrolled = False
    monkeypatch.setattr(student_home, "note_library",
                        lambda db, user, **kwargs: pytest.fail(
                            "permission must be decided before the query"))
    assert e.client.get(
        f"/api/v1/student/notes?course_id={e.course.id}").status_code == 403
    assert e.client.get(
        f"/api/v1/student/courses/{e.course.id}/lectures").status_code == 403


def test_only_the_owning_teacher_may_set_a_course_s_academic_context(environment):
    e = environment
    # A student enrolled in the course still cannot relabel it.
    refused = e.client.put(
        f"/api/v1/student/courses/{e.course.id}/academic-context",
        json={"academic_context_id": None})
    assert refused.status_code == 403

    e.user.role = UserRole.TEACHER
    e.user.id = e.course.teacher_id
    allowed = e.client.put(
        f"/api/v1/student/courses/{e.course.id}/academic-context",
        json={"academic_context_id": None})
    assert allowed.status_code == 200
    assert allowed.json() is None


def test_preferences_reject_a_style_the_tutor_does_not_support(environment):
    assert environment.client.patch(
        "/api/v1/student/preferences",
        json={"explanation_style": "socratic"}).status_code == 422


def test_preferences_reject_unknown_fields(environment):
    # `extra="forbid"`, so a client cannot smuggle a column name into the update.
    assert environment.client.patch(
        "/api/v1/student/preferences",
        json={"role": "teacher"}).status_code == 422
