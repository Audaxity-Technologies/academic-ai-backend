"""Inviting tells the caller nothing about who holds an address.

These tests are about the decision logic rather than the storage: what the
service looks up, what it refuses, and when. The point of the feature is that
inviting is incurious — it must not consult the users table at all — and that
every check which used to gate enrolment still runs, at acceptance.
"""
import os
from datetime import UTC, datetime, timedelta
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
from app.models.course_invitation import (
    INVITATION_ACCEPTED, INVITATION_DECLINED, INVITATION_PENDING,
    INVITATION_REVOKED,
)
from app.services.course_invitation_service import CourseInvitationService


def _teacher():
    return SimpleNamespace(id=uuid4(), role=UserRole.TEACHER,
                           full_name="Ada Byron", email="ada@example.invalid")


def _student(email="pat@example.invalid"):
    return SimpleNamespace(id=uuid4(), role=UserRole.STUDENT,
                           full_name="Pat Student", email=email)


def _course(institution_id=None):
    return SimpleNamespace(id=uuid4(), name="Demo Physics", code="PHY",
                           institution_id=institution_id, students=[])


def _db(scalar_returns=None):
    """A session that answers `scalar` from a script and records what was added."""
    db = Mock()
    db.added = []
    answers = list(scalar_returns or [])
    db.scalar.side_effect = lambda *a, **k: answers.pop(0) if answers else None
    db.add.side_effect = db.added.append
    return db


def test_inviting_never_looks_the_address_up():
    """The whole point: the answer cannot depend on who holds the address.

    One query is allowed — the check for an invitation already pending for this
    course and address. Nothing may ask the users table anything.
    """
    db = _db([None])
    service = CourseInvitationService(db)
    invitation = service.invite(_course(), "Someone@Example.invalid", _teacher())

    assert db.scalar.call_count == 1
    assert invitation.email == "someone@example.invalid"   # stored normalised
    assert invitation.status == INVITATION_PENDING
    assert invitation.expires_at > datetime.now(UTC)


def test_inviting_the_same_address_twice_renews_one_invitation():
    """A teacher clicking again must not leave the student two to answer."""
    existing = SimpleNamespace(
        id=uuid4(), status=INVITATION_PENDING, email="pat@example.invalid",
        expires_at=datetime.now(UTC) + timedelta(days=1), invited_by_id=uuid4())
    db = _db([existing])
    teacher = _teacher()

    again = CourseInvitationService(db).invite(
        _course(), "pat@example.invalid", teacher)

    assert again is existing
    assert again.invited_by_id == teacher.id
    assert again.expires_at > datetime.now(UTC) + timedelta(days=80)
    assert db.added == []


def test_only_a_teacher_may_invite():
    service = CourseInvitationService(_db())
    with pytest.raises(HTTPException) as refused:
        service.invite(_course(), "pat@example.invalid", _student())
    assert refused.value.status_code == 403


def _pending(email="pat@example.invalid", course_id=None, days=30):
    return SimpleNamespace(
        id=uuid4(), course_id=course_id or uuid4(), email=email,
        status=INVITATION_PENDING, invited_by_id=uuid4(),
        expires_at=datetime.now(UTC) + timedelta(days=days),
        responded_at=None, responded_by_id=None)


def test_accepting_enrols_and_records_who_answered():
    course = _course()
    invitation = _pending(course_id=course.id)
    student = _student()
    db = _db([invitation])
    db.get.return_value = course

    joined = CourseInvitationService(db).accept(invitation.id, student)

    assert joined is course
    assert [s.id for s in course.students] == [student.id]
    assert invitation.status == INVITATION_ACCEPTED
    assert invitation.responded_by_id == student.id
    assert invitation.responded_at is not None


def test_accepting_twice_does_not_enrol_twice():
    course = _course()
    invitation = _pending(course_id=course.id)
    student = _student()
    course.students.append(student)
    db = _db([invitation])
    db.get.return_value = course

    CourseInvitationService(db).accept(invitation.id, student)

    assert len(course.students) == 1


def test_an_invitation_addressed_to_someone_else_reads_as_missing():
    """404 rather than 403: "not yours" would confirm that it exists."""
    db = _db([None])
    with pytest.raises(HTTPException) as refused:
        CourseInvitationService(db).accept(uuid4(), _student("other@example.invalid"))
    assert refused.value.status_code == 404


def test_an_expired_invitation_cannot_be_claimed():
    invitation = _pending(days=-1)
    db = _db([invitation])
    with pytest.raises(HTTPException) as refused:
        CourseInvitationService(db).accept(invitation.id, _student())
    assert refused.value.status_code == 404


def test_the_institution_rule_is_applied_at_acceptance():
    """The old rule, moved to where refusing it leaks nothing.

    Inviting an address outside the institution now succeeds and says nothing.
    The person holding it is told, on accepting, that the course is not open to
    them — which they may be told, because they proved the address is theirs.
    """
    course = _course(institution_id=uuid4())
    invitation = _pending(course_id=course.id)
    student = _student()
    # First scalar: the invitation. Second: the membership lookup, which finds none.
    db = _db([invitation, None])
    db.get.return_value = course

    with pytest.raises(HTTPException) as refused:
        CourseInvitationService(db).accept(invitation.id, student)

    assert refused.value.status_code == 403
    assert course.students == []
    assert invitation.status == INVITATION_PENDING


def test_a_teacher_account_cannot_accept_a_student_invitation():
    course = _course()
    invitation = _pending(course_id=course.id, email="ada@example.invalid")
    db = _db([invitation])
    db.get.return_value = course

    with pytest.raises(HTTPException) as refused:
        CourseInvitationService(db).accept(invitation.id, _teacher())

    assert refused.value.status_code == 403
    assert course.students == []


def test_declining_is_recorded_rather_than_forgotten():
    """A teacher must be able to tell a refusal from silence."""
    invitation = _pending()
    student = _student()
    db = _db([invitation])

    answered = CourseInvitationService(db).decline(invitation.id, student)

    assert answered.status == INVITATION_DECLINED
    assert answered.responded_by_id == student.id


def test_revoking_ends_a_pending_invitation():
    course = _course()
    invitation = _pending(course_id=course.id)
    db = _db([invitation])

    ended = CourseInvitationService(db).revoke(invitation.id, course)

    assert ended.status == INVITATION_REVOKED
    assert ended.responded_at is not None
    # Nobody answered it, so nobody is recorded as having done so.
    assert ended.responded_by_id is None
