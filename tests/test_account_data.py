"""Taking your data with you, and taking it off the platform.

The tests that matter here are the refusals. An export that quietly omits a
category is a misleading answer to "what do you hold about me", and a deletion
that quietly destroys other people's material is worse than one that refuses.
"""
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

if os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1":
    os.environ.setdefault("DATABASE_URL",
                          "postgresql+psycopg://test:test@localhost/audaxity_test_unused")
os.environ["JWT_SECRET_KEY"] = "audaxity-test-only-not-a-real-secret"

import pytest
from fastapi import HTTPException

from app.core.constants import LectureStatus, UserRole
from app.services.account_data_service import AccountDataService
from app.services.retention import purge_expired_media


def _user(role=UserRole.STUDENT):
    return SimpleNamespace(id=uuid4(), role=role, full_name="Pat Student",
                           email="pat@example.invalid",
                           created_at=datetime.now(UTC))


def _db():
    db = Mock()
    db.scalars.return_value.all.return_value = []
    db.scalars.return_value = Mock(all=Mock(return_value=[]))
    return db


def test_the_export_names_every_category_even_when_empty():
    """A missing key reads as "we hold nothing of that kind", which is a claim.

    An export that only lists the categories with rows in them cannot be checked
    by the person reading it: they cannot tell "no tutor conversations" from
    "tutor conversations not included".
    """
    service = AccountDataService(_db())
    data = service.export(_user())

    for expected in (
        "account",
        "courses_you_are_enrolled_in",
        "course_invitations",
        "saved_items",
        "notifications",
        "flashcards",
        "study_goals",
        "what_the_system_concluded_about_your_understanding",
        "tutor_conversations",
    ):
        assert expected in data, f"export is missing {expected}"


def test_the_export_never_carries_the_password_hash():
    data = AccountDataService(_db()).export(_user())
    assert "password" not in str(data).lower()


def test_a_teacher_who_still_owns_courses_is_refused_by_name():
    """Deleting them would take a term of notes from the students revising."""
    teacher = _user(UserRole.TEACHER)
    db = _db()
    db.scalars.return_value = Mock(all=Mock(return_value=[]))
    owned = [SimpleNamespace(id=uuid4(), name="Demo Physics"),
             SimpleNamespace(id=uuid4(), name="Demo Chemistry")]
    db.scalars.return_value = Mock(all=Mock(return_value=owned))
    db.scalars.side_effect = lambda *a, **k: Mock(
        all=Mock(return_value=owned), __iter__=lambda s: iter(owned))

    with pytest.raises(HTTPException) as refused:
        AccountDataService(db).delete(teacher)

    assert refused.value.status_code == 409
    # The sentence has to say which courses, or the teacher cannot act on it.
    assert "Demo Physics" in refused.value.detail
    assert "Demo Chemistry" in refused.value.detail
    db.delete.assert_not_called()


def test_a_teacher_who_owns_nothing_deletes_like_anyone_else():
    teacher = _user(UserRole.TEACHER)
    db = _db()
    db.scalars.side_effect = lambda *a, **k: Mock(
        all=Mock(return_value=[]), __iter__=lambda s: iter([]))

    AccountDataService(db).delete(teacher)

    db.delete.assert_called_once_with(teacher)
    db.commit.assert_called_once()


# -- retention ------------------------------------------------------------


class _Lecture(SimpleNamespace):
    pass


def _old_lecture(tmp_path, status=LectureStatus.COMPLETED, days=200):
    recording = tmp_path / "uploads" / f"{uuid4().hex}.webm"
    recording.parent.mkdir(parents=True, exist_ok=True)
    recording.write_bytes(b"x" * 2048)
    working = tmp_path / "debug" / uuid4().hex
    working.mkdir(parents=True, exist_ok=True)
    (working / "01_full_transcript.txt").write_text("spoken words")
    return _Lecture(
        id=uuid4(), status=status,
        created_at=datetime.now(UTC) - timedelta(days=days),
        source_path=str(recording), debug_path=str(working),
        transcript_path=str(working / "01_full_transcript.txt"))


def _retention_db(lectures):
    db = Mock()
    db.scalars.return_value = Mock(all=Mock(return_value=lectures))
    return db


def test_an_old_finished_lecture_loses_its_recording_and_working_folder(tmp_path):
    lecture = _old_lecture(tmp_path)
    db = _retention_db([lecture])

    report = purge_expired_media(db)

    assert not Path(lecture.source_path or "/nonexistent").exists() or lecture.source_path is None
    assert report.recordings_removed == 1
    assert report.debug_folders_removed == 1
    assert report.bytes_freed > 0
    # The row must not keep pointing at a file that is gone: a stored path for a
    # deleted file offers a download that fails.
    assert lecture.source_path is None
    assert lecture.debug_path is None
    assert lecture.transcript_path is None


def test_a_failed_lecture_keeps_its_recording(tmp_path):
    """Retry makes the notes again from it. Purging turns recoverable into lost."""
    lecture = _old_lecture(tmp_path, status=LectureStatus.FAILED)
    db = _retention_db([lecture])

    report = purge_expired_media(db)

    assert report.recordings_removed == 0
    assert report.skipped_unfinished == 1
    assert Path(lecture.source_path).exists()


def test_a_dry_run_deletes_nothing(tmp_path):
    lecture = _old_lecture(tmp_path)
    db = _retention_db([lecture])

    report = purge_expired_media(db, dry_run=True)

    assert report.recordings_removed == 1       # it reports what it would do
    assert Path(lecture.source_path).exists()   # and does none of it
    assert lecture.debug_path is not None
    db.commit.assert_not_called()


def test_a_missing_file_still_clears_the_stored_path(tmp_path):
    lecture = _old_lecture(tmp_path)
    Path(lecture.source_path).unlink()

    purge_expired_media(_retention_db([lecture]))

    assert lecture.source_path is None
