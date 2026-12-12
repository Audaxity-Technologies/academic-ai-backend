"""The student's home screen and account, in as few requests as the screen allows.

Nothing here takes a student identifier. Every route reads the authenticated user's own
rows, so there is no URL to edit to reach somebody else's dashboard, bookmarks,
notifications or preferences.
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, EmailStr
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.course import Course
from app.models.user import User
from app.schemas.student_experience import (
    AcademicContextInput, AcademicContextResponse, BookmarkCreate, BookmarkList,
    BookmarkResponse, CourseContextUpdate, CourseLecture, LibraryFacets,
    NoteLibraryResponse, PreferencesUpdate, StudentDashboard, StudentProfileResponse,
)
from app.schemas.course_invitation import InvitationForMe
from app.services.course_invitation_service import CourseInvitationService
from app.services.course_service import CourseService
from app.services.recording_consent_service import RecordingConsentService
from app.services.academic_context_service import (
    attach_to_course, create_context, describe_context, list_contexts,
    segment_labels, update_context,
)
from app.services.notes_library_service import (
    course_lectures, library_facets, note_library,
)
from app.services.student_dashboard_service import dashboard
from app.services.student_profile_service import (
    add_bookmark, describe_profile, get_profile, list_bookmarks, remove_bookmark,
    set_profile_context, update_preferences,
)

router = APIRouter(prefix="/student", tags=["Student experience"])


@router.get("/dashboard", response_model=StudentDashboard)
def home(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Everything the home screen shows, assembled in one authenticated request."""
    return dashboard(db, user)


# --- Account ---------------------------------------------------------------------------

@router.get("/profile", response_model=StudentProfileResponse)
def profile(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """This student's own profile, academic context and courses."""
    return describe_profile(db, user, get_profile(db, user))


@router.patch("/preferences", response_model=StudentProfileResponse)
def preferences(body: PreferencesUpdate, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    """Change how material is explained and when reminders are offered.

    A preference never changes what this student may see; access stays with enrolment
    and the approval state of the material.
    """
    update_preferences(db, user, body.model_dump(exclude_unset=True))
    return describe_profile(db, user, get_profile(db, user))


@router.put("/profile/academic-context", response_model=StudentProfileResponse)
def choose_context(body: CourseContextUpdate, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    """Say which grade, batch or semester this student is in."""
    set_profile_context(db, user, body.academic_context_id)
    return describe_profile(db, user, get_profile(db, user))


# --- Academic contexts -----------------------------------------------------------------

@router.get("/academic-contexts", response_model=list[AcademicContextResponse])
def contexts(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Contexts this user may read: their own, and those of their courses."""
    return [describe_context(context) for context in list_contexts(db, user)]


@router.get("/academic-contexts/labels")
def labels(user: User = Depends(get_current_user)):
    """What each segment calls each academic field, so screens need no segment logic."""
    return segment_labels()


@router.post("/academic-contexts", response_model=AcademicContextResponse,
             status_code=201)
def add_context(body: AcademicContextInput, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    return describe_context(create_context(db, user, body.model_dump()))


@router.patch("/academic-contexts/{context_id}", response_model=AcademicContextResponse)
def edit_context(context_id: UUID, body: AcademicContextInput,
                 db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    return describe_context(
        update_context(db, user, context_id, body.model_dump(exclude_unset=True)))


@router.put("/courses/{course_id}/academic-context",
            response_model=AcademicContextResponse | None)
def set_course_context(course_id: UUID, body: CourseContextUpdate,
                       db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    """Point a course at a context. Only the teacher who owns the course may do this."""
    course = attach_to_course(db, user, course_id, body.academic_context_id)
    from app.services.academic_context_service import course_context

    return describe_context(course_context(db, course))


# --- Bookmarks -------------------------------------------------------------------------

@router.get("/bookmarks", response_model=BookmarkList)
def bookmarks(kind: str | None = None, course_id: UUID | None = None,
              limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0),
              db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """This student's bookmarks. Any whose material they can no longer open is omitted."""
    if course_id is not None:
        CourseService(db).get_course_for_user(course_id, user)
    return list_bookmarks(db, user, kind=kind, course_id=course_id, limit=limit,
                          offset=offset)


@router.post("/bookmarks", response_model=BookmarkResponse, status_code=201)
def create_bookmark(body: BookmarkCreate, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    """Mark something to come back to, after checking this student may open it."""
    return add_bookmark(db, user, body.kind, body.target_id, body.note)


@router.delete("/bookmarks/{bookmark_id}", status_code=204)
def delete_bookmark(bookmark_id: UUID, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    remove_bookmark(db, user, bookmark_id)


# --- Notes library ---------------------------------------------------------------------

@router.get("/notes", response_model=NoteLibraryResponse)
def notes(course_id: UUID | None = None, lecture_id: UUID | None = None,
          topic_id: UUID | None = None, search: str | None = None,
          since: datetime | None = None, until: datetime | None = None,
          bookmarked: bool = False, limit: int = Query(20, ge=1, le=50),
          offset: int = Query(0, ge=0), db: Session = Depends(get_db),
          user: User = Depends(get_current_user)):
    """Notes across every course this student is in.

    Enrolment and the note's approval state are applied in SQL, so no combination of
    filters returns an unapproved note to a student.
    """
    if course_id is not None:
        # Checked at the boundary as well as in the query, which is the convention
        # every other course-scoped route here follows.
        CourseService(db).get_course_for_user(course_id, user)
    return note_library(db, user, course_id=course_id, lecture_id=lecture_id,
                        topic_id=topic_id, search=search, since=since, until=until,
                        bookmarked=bookmarked, limit=limit, offset=offset)


@router.get("/notes/facets", response_model=LibraryFacets)
def facets(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """What the library can be filtered by, counted from what this student may see."""
    return library_facets(db, user)


@router.get("/courses/{course_id}/lectures", response_model=list[CourseLecture])
def lectures(course_id: UUID, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    """Lectures of one course, saying for each whether its notes are readable yet."""
    CourseService(db).get_course_for_user(course_id, user)
    return course_lectures(db, user, course_id)


@router.get("/invitations", response_model=list[InvitationForMe])
def my_invitations(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Courses that have invited this person and are waiting for an answer.

    Matched on the signed-in person's own address, so an invitation written for
    someone who had not signed up yet appears as soon as they do.
    """
    service = CourseInvitationService(db)
    out = []
    for invitation in service.waiting_for(current_user):
        course = db.get(Course, invitation.course_id)
        if course is None:
            continue
        inviter = db.get(User, invitation.invited_by_id)
        out.append(InvitationForMe(
            id=invitation.id,
            course_id=course.id,
            course_name=course.name,
            course_code=getattr(course, "code", None),
            invited_by=inviter.full_name if inviter else "A teacher",
            created_at=invitation.created_at,
            expires_at=invitation.expires_at,
        ))
    return out


@router.post("/invitations/{invitation_id}/accept", status_code=200)
def accept_invitation(
    invitation_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Join the course this invitation is for."""
    course = CourseInvitationService(db).accept(invitation_id, current_user)
    return {"course_id": str(course.id), "course_name": course.name}


@router.post("/invitations/{invitation_id}/decline", status_code=200)
def decline_invitation(
    invitation_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Refuse the invitation. The teacher sees that it was answered."""
    invitation = CourseInvitationService(db).decline(invitation_id, current_user)
    return {"status": invitation.status}


class RecordingAnswer(BaseModel):
    """A student's answer about being recorded in one course."""

    granted: bool
    # Declared, never inferred: this platform has never asked for a date of
    # birth, and guessing a child's age wrong is the expensive direction.
    is_minor: bool = False
    guardian_email: EmailStr | None = None


@router.get("/courses/{course_id}/recording-consent")
def my_recording_consent(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """What this person has said about being recorded in this course."""
    service = RecordingConsentService(db)
    service.course_for(course_id, current_user)
    row = service.mine(course_id, current_user)
    if row is None:
        return {"answered": False}
    return {
        "answered": True,
        "decision": row.decision,
        "is_minor": row.is_minor,
        "decided_at": row.decided_at,
        "withdrawn_at": row.withdrawn_at,
    }


@router.post("/courses/{course_id}/recording-consent")
def answer_recording_consent(
    course_id: UUID,
    body: RecordingAnswer,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Agree, or object, to being recorded in this course."""
    service = RecordingConsentService(db)
    course = service.course_for(course_id, current_user)
    row = service.answer(
        course, current_user, granted=body.granted, is_minor=body.is_minor,
        guardian_email=str(body.guardian_email) if body.guardian_email else None)
    return {"decision": row.decision, "decided_at": row.decided_at}


@router.delete("/courses/{course_id}/recording-consent")
def withdraw_recording_consent(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Withdraw an agreement given earlier. A right, not an edit."""
    service = RecordingConsentService(db)
    course = service.course_for(course_id, current_user)
    row = service.withdraw(course, current_user)
    return {"decision": row.decision, "withdrawn_at": row.withdrawn_at}
