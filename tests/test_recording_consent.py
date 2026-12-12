"""A class that has not been told it is recorded does not get recorded.

The gate is the feature. A consent screen that records an answer but lets the
recording happen anyway is worse than nothing: it produces an audit trail
showing the institution knew the obligation and ignored it.
"""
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
from fastapi import HTTPException

from app.core.constants import UserRole
from app.models.recording_consent import (
    CONSENT_DECLINED, CONSENT_GRANTED, CONSENT_WITHDRAWN,
)
from app.services.recording_consent_service import (
    NOTICE_TEXT, RecordingConsentService,
)


def _student(name="Pat Student"):
    return SimpleNamespace(id=uuid4(), role=UserRole.STUDENT, full_name=name,
                           email="pat@example.invalid")


def _teacher():
    return SimpleNamespace(id=uuid4(), role=UserRole.TEACHER,
                           full_name="Ada Byron", email="ada@example.invalid")


def _course(teacher, students=None):
    return SimpleNamespace(id=uuid4(), name="Demo Physics",
                           teacher_id=teacher.id, students=students or [])


def _db(scalars=None):
    db = Mock()
    db.added = []
    answers = list(scalars or [])
    db.scalar.side_effect = lambda *a, **k: answers.pop(0) if answers else None
    db.add.side_effect = db.added.append
    return db


# -- the gate ---------------------------------------------------------------


def test_recording_is_refused_until_the_class_has_been_told():
    service = RecordingConsentService(_db([None]))
    with pytest.raises(HTTPException) as refused:
        service.require_notice(uuid4())
    assert refused.value.status_code == 409
    assert "has not been told" in refused.value.detail


def test_recording_is_allowed_once_the_teacher_has_confirmed():
    notice = SimpleNamespace(course_id=uuid4(), notice_text=NOTICE_TEXT)
    RecordingConsentService(_db([notice])).require_notice(notice.course_id)


def test_the_notice_is_stored_in_the_words_that_were_shown():
    """The record has to mean something after the page is rewritten."""
    teacher = _teacher()
    course = _course(teacher)
    db = _db([None])

    RecordingConsentService(db).acknowledge(course, teacher)

    assert len(db.added) == 1
    assert db.added[0].notice_text == NOTICE_TEXT
    assert db.added[0].acknowledged_by_id == teacher.id


def test_only_this_course_s_teacher_can_confirm_the_notice():
    course = _course(_teacher())
    with pytest.raises(HTTPException) as refused:
        RecordingConsentService(_db()).acknowledge(course, _teacher())
    assert refused.value.status_code == 403


def test_confirming_twice_does_not_make_a_second_notice():
    teacher = _teacher()
    course = _course(teacher)
    existing = SimpleNamespace(course_id=course.id, notice_text=NOTICE_TEXT)
    db = _db([existing])

    again = RecordingConsentService(db).acknowledge(course, teacher)

    assert again is existing
    assert db.added == []


# -- who may read the notice ------------------------------------------------


def test_a_student_may_read_the_notice_about_themselves():
    """`CourseService.get_course` refuses students; this must not.

    A person being recorded is entitled to read the words their teacher
    confirmed. Routing the notice through the teacher-side accessor made every
    student's request a 403 — found by calling it as a student rather than by
    reading the code.
    """
    student = _student()
    course = _course(_teacher(), students=[student])
    db = Mock()
    db.get.return_value = course

    assert RecordingConsentService(db).course_for(course.id, student) is course


def test_the_teacher_may_read_it_too():
    teacher = _teacher()
    course = _course(teacher)
    db = Mock()
    db.get.return_value = course

    assert RecordingConsentService(db).course_for(course.id, teacher) is course


def test_someone_outside_the_course_is_told_it_does_not_exist():
    """404 rather than 403, so a course id cannot be probed."""
    course = _course(_teacher(), students=[])
    db = Mock()
    db.get.return_value = course

    with pytest.raises(HTTPException) as refused:
        RecordingConsentService(db).course_for(course.id, _student())

    assert refused.value.status_code == 404


# -- the student's answer ---------------------------------------------------


def test_a_student_can_agree():
    student = _student()
    course = _course(_teacher(), students=[student])
    db = _db([None])

    row = RecordingConsentService(db).answer(course, student, granted=True)

    assert row.decision == CONSENT_GRANTED
    assert row.is_minor is False


def test_a_student_can_object():
    student = _student()
    course = _course(_teacher(), students=[student])
    db = _db([None])

    row = RecordingConsentService(db).answer(course, student, granted=False)

    assert row.decision == CONSENT_DECLINED


def test_a_child_needs_a_guardian_not_their_own_click():
    """A minor's own agreement is not consent in law, so it is refused."""
    student = _student()
    course = _course(_teacher(), students=[student])

    with pytest.raises(HTTPException) as refused:
        RecordingConsentService(_db([None])).answer(
            course, student, granted=True, is_minor=True)

    assert refused.value.status_code == 422
    assert "guardian" in refused.value.detail.lower()


def test_a_child_with_a_guardian_named_is_recorded_as_such():
    student = _student()
    course = _course(_teacher(), students=[student])
    db = _db([None])

    row = RecordingConsentService(db).answer(
        course, student, granted=True, is_minor=True,
        guardian_email="  Parent@Example.invalid ")

    assert row.is_minor is True
    assert row.guardian_email == "parent@example.invalid"


def test_someone_not_in_the_course_cannot_answer_for_it():
    course = _course(_teacher(), students=[])
    with pytest.raises(HTTPException) as refused:
        RecordingConsentService(_db()).answer(course, _student(), granted=True)
    assert refused.value.status_code == 403


def test_withdrawing_is_its_own_outcome_not_a_deletion():
    """A withdrawal must never be mistaken for never having agreed."""
    student = _student()
    course = _course(_teacher(), students=[student])
    row = SimpleNamespace(course_id=course.id, user_id=student.id,
                          decision=CONSENT_GRANTED, withdrawn_at=None,
                          decided_at=datetime.now(UTC))
    db = _db([row])

    withdrawn = RecordingConsentService(db).withdraw(course, student)

    assert withdrawn.decision == CONSENT_WITHDRAWN
    assert withdrawn.withdrawn_at is not None


def test_objections_are_collected_for_the_teacher_to_act_on():
    """Software cannot unrecord a room; a person can act, so they are told."""
    course_id = uuid4()
    declined = SimpleNamespace(user_id=uuid4(), decision=CONSENT_DECLINED)
    db = Mock()
    db.scalars.return_value = [declined]

    rows = RecordingConsentService(db).objections(course_id)

    assert [r.decision for r in rows] == [CONSENT_DECLINED]
