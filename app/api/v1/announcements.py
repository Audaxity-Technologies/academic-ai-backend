"""What the class was told: reading it, approving it, writing it.

A student reads only what the teacher has passed on. The teacher sees the
pending ones too, because answering them is the work — and the pending list is
what the dashboard counts.
"""
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.services.announcement_service import AnnouncementService
from app.services.course_service import CourseService

router = APIRouter(prefix="/courses", tags=["Announcements"])


class AnnouncementResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    course_id: UUID
    lecture_id: UUID | None = None
    source: str
    kind: str
    text: str
    # The teacher's own words from the transcript. Only the teacher sees this
    # field filled: a student reads the announcement, not a check on it.
    heard: str | None = None
    happens_on: date | None = None
    status: str
    created_at: object


class AnnouncementWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    kind: str = "other"
    happens_on: date | None = None


class AnnouncementApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The teacher may correct the wording as they approve it. Doing so makes
    # the announcement theirs rather than something heard in class.
    text: str | None = Field(default=None, max_length=2000)


@router.get("/{course_id}/announcements", response_model=list[AnnouncementResponse])
def course_announcements(course_id: UUID, db: Session = Depends(get_db),
                         user: User = Depends(get_current_user)):
    """What this class was told. Students see only what was passed on."""
    course = CourseService(db).get_course_for_user(course_id, user)
    rows = AnnouncementService(db).for_course(course, user)
    if user.role != "teacher":
        # `heard` is the teacher's checking aid, not the student's reading.
        for row in rows:
            row.heard = None
    return rows


@router.post("/{course_id}/announcements", response_model=AnnouncementResponse,
             status_code=201)
def write_announcement(course_id: UUID, body: AnnouncementWrite,
                       db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    """The teacher's own announcement, published as written."""
    course = CourseService(db).get_course_for_user(course_id, user)
    return AnnouncementService(db).write(
        course, user, body.text, body.kind, body.happens_on)


@router.post("/{course_id}/announcements/{announcement_id}/approve",
             response_model=AnnouncementResponse)
def approve_announcement(course_id: UUID, announcement_id: UUID,
                         body: AnnouncementApproval | None = None,
                         db: Session = Depends(get_db),
                         user: User = Depends(get_current_user)):
    """Pass it on to the class, as heard or as corrected."""
    course = CourseService(db).get_course_for_user(course_id, user)
    return AnnouncementService(db).approve(
        course, user, announcement_id, body.text if body else None)


@router.post("/{course_id}/announcements/{announcement_id}/dismiss",
             response_model=AnnouncementResponse)
def dismiss_announcement(course_id: UUID, announcement_id: UUID,
                         db: Session = Depends(get_db),
                         user: User = Depends(get_current_user)):
    """It was misheard, or it does not matter. The class is never told."""
    course = CourseService(db).get_course_for_user(course_id, user)
    return AnnouncementService(db).dismiss(course, user, announcement_id)
