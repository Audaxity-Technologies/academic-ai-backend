"""A lecture has one note, and a teacher can ask for it to be written again.

Regenerating used to insert a second note row. The model declared `lecture_id`
unique but the migration only made a plain index, so PostgreSQL allowed it, and
`get_by_lecture` had no ordering — which of the two notes a teacher saw was
decided by the query planner. Regenerating a real lecture meant deleting the old
row by hand first.

Approved notes are the line this must not cross. Approval is the teacher's
signature and students read from it, so it is never replaced in the background.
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

from app.core.constants import NoteStatus
from app.models.note import Note
from app.services.lecture_service import APPROVED_NOTE_KEPT, LectureService


def _service(existing: Note | None):
    service = LectureService(Mock())
    service.note_repository = Mock()
    service.note_repository.get_by_lecture.return_value = existing
    service.note_repository.create = Mock()
    return service


def _note(status=NoteStatus.DRAFT):
    return Note(id=uuid4(), lecture_id=uuid4(), title="First attempt",
                content={"sections": [{"heading": "Old"}]}, status=status)


def _lecture():
    return SimpleNamespace(id=uuid4(), pdf_path=None, html_path=None)


def test_the_first_note_is_created():
    service = _service(None)

    service.save_note(lecture=_lecture(), title="Greedy", content={"sections": []})

    assert service.note_repository.create.called


def test_a_second_run_replaces_the_draft_rather_than_adding_a_row():
    existing = _note()
    service = _service(existing)

    note = service.save_note(lecture=_lecture(), title="Greedy, again",
                             content={"sections": [{"heading": "New"}]},
                             pdf_path="out.pdf")

    assert note is existing
    assert not service.note_repository.create.called, "a second row was inserted"
    assert existing.title == "Greedy, again"
    assert existing.content == {"sections": [{"heading": "New"}]}
    assert existing.pdf_path == "out.pdf"


def test_replacing_returns_the_note_to_draft():
    """However it got there, a freshly written note has not been reviewed."""
    existing = _note(status=NoteStatus.REJECTED)
    service = _service(existing)

    service.save_note(lecture=_lecture(), title="t", content={"sections": []})

    assert existing.status == NoteStatus.DRAFT


def test_an_approved_note_is_never_replaced():
    existing = _note(status=NoteStatus.APPROVED)
    service = _service(existing)

    with pytest.raises(ValueError) as refused:
        service.save_note(lecture=_lecture(), title="t", content={"sections": []})

    assert str(refused.value) == APPROVED_NOTE_KEPT
    assert existing.title == "First attempt", "approved content was overwritten"


def test_the_lecture_keeps_the_paths_of_the_note_that_is_current():
    existing = _note()
    service = _service(existing)
    lecture = _lecture()

    service.save_note(lecture=lecture, title="t", content={"sections": []},
                      pdf_path="new.pdf", html_path="new.html")

    assert lecture.pdf_path == "new.pdf"
    assert lecture.html_path == "new.html"
