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
from app.schemas.lecture_script import (
    CourseLectureRequest, CourseLectureResponse, LectureScriptRequest,
    LectureScriptResponse,
)
from app.services.lecture_script_service import (
    DEFAULT_LANGUAGE, DEFAULT_STYLE, LANGUAGES, describe, existing_script,
    generate_script,
)
from app.services import course_lecture_service as course_lecture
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


# ---- a lecture across several notes ------------------------------------------


def _course_of(db: Session, note) -> UUID:
    """The course a note belongs to, via its lecture."""
    from app.models.lecture import Lecture

    lecture = db.get(Lecture, note.lecture_id)
    if lecture is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "The class these notes came from no longer exists")
    return lecture.course_id


@router.get("/{note_id}/course-lecture", response_model=CourseLectureResponse)
def get_course_lecture(note_id: UUID, scope: str = "module",
                       target_minutes: int = 30, style: str | None = None,
                       language: str | None = None,
                       db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    """The stored lecture for this stretch of the course, if one has been written.

    `stale` is true when any note it speaks from has been edited or withdrawn since,
    which matters more here than for one note: a half-hour lecture across a module can
    be made wrong by a single class being re-approved.
    """
    note = readable_note(db, user, note_id)
    scope, minutes, style, language = course_lecture.checked_request(
        scope, target_minutes, preferred_style(db, user, style),
        language or DEFAULT_LANGUAGE)
    script = course_lecture.existing_lecture(db, note.id, scope, minutes,
                                             style, language)
    if script is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "No lecture has been written for this yet",
        )
    return course_lecture.describe(script, course_lecture.is_stale(db, script))


@router.get("/{note_id}/course-lecture/sources")
def course_lecture_sources(note_id: UUID, scope: str = "module",
                           db: Session = Depends(get_db),
                           user: User = Depends(get_current_user)):
    """Which classes a lecture at this scope would speak from, before writing it.

    Asked by the player so a student can see what they are about to be taught — and
    how many classes it covers — before spending a generation on it.
    """
    note = readable_note(db, user, note_id)
    course_id = _course_of(db, note)
    scope, _, _, _ = course_lecture.checked_request(scope, 30, DEFAULT_STYLE,
                                                    DEFAULT_LANGUAGE)
    sources = course_lecture.resolve_sources(db, note, course_id, user, scope)
    return {
        "scope": scope,
        "course_id": course_id,
        "sources": [
            {"note_id": item["note"].id, "title": item["title"],
             "number": item["number"]}
            for item in sources
        ],
    }


@router.post("/{note_id}/course-lecture",
             dependencies=[Depends(spend_ai_allowance)],
             response_model=CourseLectureResponse,
             status_code=status.HTTP_201_CREATED)
def write_course_lecture(note_id: UUID, body: CourseLectureRequest,
                         db: Session = Depends(get_db),
                         user: User = Depends(get_current_user)):
    """Write a lecture of the asked-for length across the asked-for stretch.

    This is several model calls, one per class it speaks from, so the result is stored
    and reused. Asking again returns what is stored unless a source has changed or
    `refresh` is set.
    """
    note = readable_note(db, user, note_id)
    course_id = _course_of(db, note)
    style = preferred_style(db, user, body.style)
    language = body.language or DEFAULT_LANGUAGE
    if language not in LANGUAGES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "That language is not supported for lectures")
    scope, minutes, style, language = course_lecture.checked_request(
        body.scope, body.target_minutes, style, language)

    script = course_lecture.existing_lecture(db, note.id, scope, minutes,
                                             style, language)
    if script is not None and not body.refresh:
        if not course_lecture.is_stale(db, script):
            return course_lecture.describe(script, False)
    script = course_lecture.generate(db, note, course_id, user, scope, minutes,
                                     style, language)
    return course_lecture.describe(script, False)
