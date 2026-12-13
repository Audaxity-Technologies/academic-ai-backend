"""What the class was told, and the teacher's gate in front of it.

Two things are worth pinning. The extraction must refuse rather than guess —
a hallucinated test tomorrow costs thirty students a night. And nothing reaches
a student without the teacher having said yes to those exact words.
"""
import os
from datetime import UTC, date, datetime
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
from app.models.announcement import (
    SOURCE_SPOKEN, SOURCE_TEACHER, STATUS_DISMISSED, STATUS_PENDING,
    STATUS_PUBLISHED,
)
from app.services import announcement_service as mod
from app.services.announcement_service import AnnouncementService, _clean


def _teacher():
    return SimpleNamespace(id=uuid4(), role=UserRole.TEACHER)


def _student():
    return SimpleNamespace(id=uuid4(), role=UserRole.STUDENT)


def _course(teacher):
    return SimpleNamespace(id=uuid4(), teacher_id=teacher.id)


def _pending(course_id, text="There is a test on Thursday."):
    return SimpleNamespace(
        id=uuid4(), course_id=course_id, lecture_id=uuid4(),
        source=SOURCE_SPOKEN, kind="test", text=text, heard="we have a test Thursday",
        happens_on=None, status=STATUS_PENDING, approved_by_id=None,
        approved_at=None, created_at=datetime.now(UTC))


def _db(scalar=None):
    db = Mock()
    db.added = []
    db.scalar.return_value = scalar
    db.add.side_effect = db.added.append
    return db


# -- the extraction refuses rather than guesses ----------------------------


def test_a_malformed_answer_yields_nothing():
    """Anything odd is dropped, never repaired into an instruction."""
    assert _clean("not json at all") == []
    assert _clean({"announcements": "a string"}) == []
    assert _clean({"announcements": [{"text": "   "}]}) == []
    assert _clean({}) == []


def test_an_unparseable_date_becomes_no_date_rather_than_a_guess():
    [item] = _clean({"announcements": [
        {"text": "Bring your manual.", "kind": "bring", "when": "next week"}]})
    assert item["happens_on"] is None


def test_an_unknown_kind_falls_back_rather_than_being_invented():
    [item] = _clean({"announcements": [
        {"text": "Something.", "kind": "emergency-drill"}]})
    assert item["kind"] == "other"


def test_a_real_date_is_kept():
    [item] = _clean({"announcements": [
        {"text": "Test on Thursday.", "kind": "test", "when": "2026-12-17"}]})
    assert item["happens_on"] == date(2026, 12, 17)


def test_an_ai_outage_produces_no_announcements_and_no_failure(monkeypatch):
    """The notes are the point; announcements can be typed by hand."""
    class Broken:
        def generate_content(self, **kwargs):
            raise RuntimeError("every provider failed")

    monkeypatch.setattr("app.ai.llm.llm_client.llm_client", Broken())
    assert mod.extract_from_transcript("A whole lecture about torque.") == []


def test_an_empty_transcript_is_not_sent_to_a_model(monkeypatch):
    called = []
    monkeypatch.setattr("app.ai.llm.llm_client.llm_client",
                        SimpleNamespace(generate_content=lambda **k: called.append(k)))
    assert mod.extract_from_transcript("   ") == []
    assert called == []


def test_the_prompt_says_an_empty_answer_is_the_common_one():
    """The instruction that stops a model inventing announcements to be useful."""
    prompt = mod.EXTRACTION_PROMPT.lower()
    assert "most classes contain no announcements" in prompt
    assert "do not infer" in prompt


# -- nothing reaches a student unapproved ----------------------------------


def test_a_student_sees_only_what_was_passed_on():
    captured = []

    def remember(query):
        captured.append(str(query))
        return []

    db = Mock()
    db.scalars.side_effect = remember
    course = _course(_teacher())

    AnnouncementService(db).for_course(course, _student())
    AnnouncementService(db).for_course(course, _teacher())

    student_query, teacher_query = captured
    # Both SELECT the status column, so the thing to look for is the filter
    # itself. It lives in the query rather than in the caller, so no route can
    # forget it — and the teacher's query is the one without it.
    assert "announcements.status =" in student_query
    assert "announcements.status =" not in teacher_query


def test_approving_publishes_it_and_records_who():
    teacher = _teacher()
    course = _course(teacher)
    row = _pending(course.id)
    db = _db(scalar=row)

    approved = AnnouncementService(db).approve(course, teacher, row.id)

    assert approved.status == STATUS_PUBLISHED
    assert approved.approved_by_id == teacher.id
    assert approved.approved_at is not None
    # Untouched wording stays attributed to the class it was heard in.
    assert approved.source == SOURCE_SPOKEN


def test_rewriting_it_makes_the_words_the_teachers_own():
    """Presenting a teacher's rewrite as something heard in class is a lie."""
    teacher = _teacher()
    course = _course(teacher)
    row = _pending(course.id)
    db = _db(scalar=row)

    approved = AnnouncementService(db).approve(
        course, teacher, row.id, text="There is a test on Friday, not Thursday.")

    assert approved.source == SOURCE_TEACHER
    assert approved.text == "There is a test on Friday, not Thursday."


def test_dismissing_keeps_the_row_so_it_is_not_offered_again():
    teacher = _teacher()
    course = _course(teacher)
    row = _pending(course.id)
    db = _db(scalar=row)

    AnnouncementService(db).dismiss(course, teacher, row.id)

    assert row.status == STATUS_DISMISSED
    db.delete.assert_not_called()


def test_a_student_cannot_approve_an_announcement():
    course = _course(_teacher())
    with pytest.raises(HTTPException) as refused:
        AnnouncementService(_db()).approve(course, _student(), uuid4())
    assert refused.value.status_code == 403


def test_another_teacher_cannot_approve_for_this_course():
    course = _course(_teacher())
    with pytest.raises(HTTPException) as refused:
        AnnouncementService(_db()).approve(course, _teacher(), uuid4())
    assert refused.value.status_code == 403


def test_a_teachers_own_announcement_needs_no_second_approval():
    """Asking someone to approve the sentence they just typed is a dialog box."""
    teacher = _teacher()
    course = _course(teacher)
    db = _db()

    written = AnnouncementService(db).write(course, teacher, "Bring your manual.")

    assert written.status == STATUS_PUBLISHED
    assert written.source == SOURCE_TEACHER
    assert written.approved_by_id == teacher.id


def test_the_same_announcement_is_not_offered_twice_after_a_retry(monkeypatch):
    """A reprocessed lecture must not re-ask the teacher what they answered."""
    lecture = SimpleNamespace(id=uuid4(), course_id=uuid4())
    monkeypatch.setattr(mod, "extract_from_transcript",
                        lambda transcript, today=None: [
                            {"text": "There is a test on Thursday.", "heard": None,
                             "kind": "test", "happens_on": None}])
    db = Mock()
    db.added = []
    db.add.side_effect = db.added.append
    db.scalars.return_value = ["There is a test on Thursday."]

    added = mod.record_for_lecture(db, lecture, "transcript")

    assert added == 0
    assert db.added == []
