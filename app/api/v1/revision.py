"""One revision document for a whole course.

Everything else in the student application is organised per lecture, which stops being
useful the night before a paper. This returns the course as a single document: the
formula sheet, the definitions, what the teacher stressed, the mistakes that cost marks,
and each lecture's own summary, in teaching order.

Assembled from approved notes without a model call, so it is instant, costs nothing, and
cannot invent a formula at the worst possible moment. Access is the course's own, so a
student sees a consolidated view of exactly the material they could already read
lecture by lecture, and nothing more.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.constants import NoteStatus, UserRole
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.services.course_service import CourseService
from app.services.note_service import NoteService
from app.services.revision_service import build_revision

router = APIRouter(prefix="/courses", tags=["Revision"])


@router.get("/{course_id}/revision")
def course_revision(course_id: UUID,
                    # The teacher previewing their course as a student sees what a
                    # student sees. It can only narrow what is returned.
                    approved_only: bool = Query(False),
                    db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    """The whole course as one document, in teaching order."""
    course = CourseService(db).get_course_for_user(course_id, user)
    notes = NoteService(db).get_course_notes(course_id)

    # A student revises from approved material only. A teacher sees their drafts too,
    # matching what the per-lecture view already does.
    visible = [note for note in notes
               if (user.role == UserRole.TEACHER and not approved_only)
               or note.status == NoteStatus.APPROVED]

    # `get_course_notes` returns newest first, which is right for "what is new" and
    # wrong here: a unit is revised in the order it was taught, because lecture four
    # assumes lecture one.
    ordered = sorted(visible, key=lambda note: note.created_at)

    document = build_revision([
        (note.title or (note.content or {}).get("title") or "Untitled lecture",
         note.content or {})
        for note in ordered
    ])
    document["course"] = {"id": str(course.id), "code": course.code,
                          "name": course.name}
    # Said plainly, because a document that looks complete and is not is worse than
    # one that admits what it is missing.
    withheld = len(notes) - len(visible)
    document["note"] = (
        "Built from your teacher's approved notes, rearranged — nothing here is "
        "generated, and every item says which lecture it came from."
        + (f" {withheld} lecture note(s) are not approved yet and are not included."
           if withheld else "")
    )
    return document
