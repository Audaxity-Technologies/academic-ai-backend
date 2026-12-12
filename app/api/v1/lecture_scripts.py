"""The lecture a set of notes can deliver about itself.

Access is the note's own: `authorize_note` decides it, so a student reaches a lecture
only for a note they could already read — enrolled in the course, and the note approved.
A lecture is derived from the note, so it can never be a way around the note's rules.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.lecture_script import LectureScriptRequest, LectureScriptResponse
from app.services.lecture_script_service import (
    DEFAULT_LANGUAGE, DEFAULT_STYLE, LANGUAGES, describe, existing_script,
    generate_script,
)
from app.services.material_access import authorize_note
from app.services.note_service import NoteService
from app.core.ai_allowance import spend_ai_allowance

router = APIRouter(prefix="/notes", tags=["Lecture mode"])


def readable_note(db: Session, user: User, note_id: UUID):
    note = NoteService(db).get_note(note_id)
    if note is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Note not found")
    # The same check the note routes make: enrolment, and approval for students.
    return authorize_note(db, user, note)


def preferred_style(db: Session, user: User, requested: str | None) -> str:
    """The student's own explanation preference, unless this request overrides it."""
    if requested:
        return requested
    from app.services.student_profile_service import get_profile

    try:
        profile = get_profile(db, user, create=False)
    except Exception:
        profile = None
    return (profile.explanation_style if profile and profile.explanation_style
            else DEFAULT_STYLE)


@router.get("/{note_id}/lecture", response_model=LectureScriptResponse)
def get_lecture(note_id: UUID, style: str | None = None,
                language: str | None = None,
                db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    """The stored lecture for these notes, if one has been written.

    Reports `stale` when the notes have been edited since the lecture was written, so
    the player can offer to rewrite it rather than narrating prose that has changed.
    """
    note = readable_note(db, user, note_id)
    script = existing_script(db, note.id, preferred_style(db, user, style),
                             language or DEFAULT_LANGUAGE)
    if script is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "No lecture has been written for these notes yet",
        )
    return describe(script, note)


@router.post("/{note_id}/lecture", dependencies=[Depends(spend_ai_allowance)], response_model=LectureScriptResponse,
             status_code=status.HTTP_201_CREATED)
def write_lecture(note_id: UUID, body: LectureScriptRequest,
                  db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    """Write the lecture for these notes, or return the one that is already current.

    Generation reads the whole note, so it is done once and reused. Asking again returns
    the stored script unless the notes have changed or `refresh` is set.
    """
    note = readable_note(db, user, note_id)
    style = preferred_style(db, user, body.style)
    language = body.language or DEFAULT_LANGUAGE
    if language not in LANGUAGES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "That language is not supported for lectures")
    script = existing_script(db, note.id, style, language)
    if script is not None and not body.refresh:
        described = describe(script, note)
        if not described["stale"]:
            return described
    return describe(generate_script(db, note, style, language), note)
