"""A course code belongs to an institution, not to the platform.

`ix_courses_code` was globally unique, so the second institution to join could
not create BCSE204L — a stranger already held it. Every Indian university uses
the same AICTE-style codes, so this was a hard stop for the second customer.
"""
import os
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

if os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1":
    os.environ.setdefault("DATABASE_URL",
                          "postgresql+psycopg://test:test@localhost/audaxity_test_unused")
os.environ["JWT_SECRET_KEY"] = "audaxity-test-only-not-a-real-secret"

import pytest
from fastapi import HTTPException

from app.core.constants import UserRole
from app.repositories.course_repository import CourseRepository
from app.services.course_service import CourseService


def _teacher():
    return SimpleNamespace(id=uuid4(), role=UserRole.TEACHER)


def _new_course(code, name="A course"):
    """A create request with every field the service reads."""
    from app.services.course_service import DELIVERY_FIELDS

    return SimpleNamespace(code=code, name=name, description=None,
                           **{field: None for field in DELIVERY_FIELDS})


def test_the_lookup_is_scoped_to_the_institution_when_there_is_one():
    db = Mock()
    captured = []
    db.scalar.side_effect = lambda q: captured.append(str(q)) or None
    institution = uuid4()

    CourseRepository(db).get_by_code_in_scope("BCSE204L", institution, uuid4())

    # Every column is in the SELECT list, so the filter is what to look at.
    where = " ".join(captured[0].split()).split(" WHERE ", 1)[1]
    assert "courses.institution_id = " in where
    # And it is not narrowed to one teacher: a code is the institution's, and
    # two of its teachers must not both create BCSE204L.
    assert "courses.teacher_id" not in where


def test_outside_an_institution_the_code_is_the_teachers_own():
    db = Mock()
    captured = []
    db.scalar.side_effect = lambda q: captured.append(str(q)) or None

    CourseRepository(db).get_by_code_in_scope("CS101", None, uuid4())

    where = " ".join(captured[0].split()).split(" WHERE ", 1)[1]
    assert "courses.institution_id IS NULL" in where
    assert "courses.teacher_id = " in where


def test_a_teacher_may_not_reuse_their_own_code():
    teacher = _teacher()
    service = CourseService(Mock())
    service.repo = Mock()
    service.repo.get_by_code_in_scope.return_value = SimpleNamespace(id=uuid4())

    with pytest.raises(HTTPException) as refused:
        service.create_course(_new_course("CS101", "Mine"), teacher)

    assert refused.value.status_code == 409
    # The old message blamed the platform for a stranger's course.
    assert "You already have" in refused.value.detail


def test_a_code_another_teacher_uses_is_no_longer_refused():
    """The defect itself: a stranger's code used to block a new course."""
    teacher = _teacher()
    service = CourseService(Mock())
    service.repo = Mock()
    # Nothing in *this* teacher's scope, though the code exists elsewhere.
    service.repo.get_by_code_in_scope.return_value = None
    service.repo.create.return_value = SimpleNamespace(id=uuid4(), code="BCSE204L")

    service.create_course(
        _new_course("BCSE204L", "Design and Analysis of Algorithms"), teacher)

    # Scoped, not global: the global lookup must not be what decides this.
    service.repo.get_by_code_in_scope.assert_called_once()
    assert service.repo.get_by_code.called is False
