"""The notes for a module, as one document a student can print.

The classes it covers are resolved with `resolve_sources` — the same function the
spoken module lecture uses — so the two can never disagree about what "this
module" means, and a PDF can never hand over material the lecture refuses to
cover. Access is the note's own, through `authorize_note`: a student gets a
document only for classes they could already read.

The file is built on request and streamed, not stored. A module PDF takes well
under a second to render and is pure derivation from the notes; keeping a copy
would only create a second thing to invalidate every time a teacher corrects a
class, and a student exporting notes they have just seen corrected would get the
old ones. The cost of rebuilding is smaller than the cost of being wrong.
"""
import re
import tempfile
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.ai.export.module_pdf import generate_module_pdf
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.services import course_lecture_service as course_lecture
from app.services.material_access import authorize_note
from app.services.note_service import NoteService

router = APIRouter(prefix="/notes", tags=["Lecture mode"])


def _readable_note(db: Session, user: User, note_id: UUID):
    note = NoteService(db).get_note(note_id)
    if note is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Note not found")
    return authorize_note(db, user, note)


def _course_of(db: Session, note) -> UUID:
    from app.models.lecture import Lecture

    lecture = db.get(Lecture, note.lecture_id)
    course_id = getattr(lecture, "course_id", None)
    if course_id is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "These notes are not attached to a course, so there is no module to "
            "export.")
    return course_id


def safe_filename(title: str, fallback: str = "notes") -> str:
    """A filename a browser and every filesystem will accept.

    Note titles are written by a teacher or a model and routinely contain
    slashes, colons and quotes. Those are stripped rather than escaped: this
    value goes into a Content-Disposition header, where a stray quote or
    newline is how a download gets a name nobody intended.
    """
    cleaned = re.sub(r"[^A-Za-z0-9 _.-]+", " ", title or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    cleaned = cleaned[:80].strip(" .")
    return f"{cleaned or fallback}.pdf"


@router.get("/{note_id}/module-notes.pdf")
def export_module_notes(
    note_id: UUID,
    scope: str = Query(
        course_lecture.MODULE,
        description="Which classes to include: this, module, or all_previous."),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The notes for these classes, combined into one PDF.

    Covers exactly the classes the module lecture would teach, in the same
    teaching order.
    """
    if scope not in course_lecture.SCOPES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Scope must be one of: {', '.join(course_lecture.SCOPES)}")

    note = _readable_note(db, user, note_id)
    course_id = _course_of(db, note)
    sources = course_lecture.resolve_sources(db, note, course_id, user, scope)

    classes = [
        {"title": item["title"], "content": item["note"].content or {}}
        for item in sources
    ]

    from app.models.course import Course

    course = db.get(Course, course_id)
    course_name = getattr(course, "name", None) or "Course notes"
    subtitle = {
        course_lecture.THIS_NOTE: "This class",
        course_lecture.MODULE: "One module",
        course_lecture.ALL_PREVIOUS: "Every class so far",
    }.get(scope, "")

    # A fresh directory per request, so two students exporting at once cannot
    # read or overwrite each other's file.
    target = Path(tempfile.mkdtemp(prefix="module-notes-")) / "module-notes.pdf"
    generate_module_pdf(
        course_name, classes, str(target),
        subtitle=subtitle,
        prepared_for=getattr(user, "full_name", None) or "",
    )

    stem = note.title or course_name
    return FileResponse(
        str(target),
        media_type="application/pdf",
        filename=safe_filename(stem if scope == course_lecture.THIS_NOTE
                               else f"{course_name} - {subtitle}"),
    )
