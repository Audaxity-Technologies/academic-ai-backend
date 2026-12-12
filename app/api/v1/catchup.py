"""What was taught while you were away.

The dates come from the student, always. This endpoint answers "what was taught between
these days", never "what did you miss" — the system holds no attendance records and no
history of which notes have been opened, and answering the second question from a
lecture's timestamp would be asserting something about the student that nobody knows.

Access is the course's own, and only approved notes are included, so this is a
rearrangement of material the student could already read.
"""
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.constants import NoteStatus, UserRole
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.flashcard import Flashcard
from app.models.lecture import Lecture
from app.models.lecture_script import NoteLectureScript
from app.models.note import Note
from app.models.user import User
from app.services.catchup_service import (
    build_catchup, clamp_window, lecture_payload,
)
from app.services.course_service import CourseService

router = APIRouter(prefix="/courses", tags=["Catch up"])


@router.get("/{course_id}/catch-up")
def catch_up(course_id: UUID,
             # Both optional: with neither, the last week, which is what "I was ill"
             # usually means.
             start: date | None = Query(None, alias="from"),
             end: date | None = Query(None, alias="to"),
             # The student's own zone, as the flashcard queue already does. "What did
             # I miss yesterday" has to mean their yesterday: computed in UTC, the
             # default window ended a day early for anyone east of Greenwich, which
             # for an India-facing product is every student.
             timezone: str = Query("UTC", min_length=1, max_length=80),
             # Student view: the teacher sees what a student sees. Only narrows.
             approved_only: bool = Query(False),
             db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    """The lectures taught in a window the student chose, and a route through each."""
    CourseService(db).get_course_for_user(course_id, user)
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(422, "Choose a supported IANA time zone") from exc
    today = datetime.now(zone).date()
    window_start, window_end = clamp_window(start, end, today)

    rows = db.execute(
        select(Lecture, Note)
        .join(Note, Note.lecture_id == Lecture.id)
        .where(Lecture.course_id == course_id)
        # Inclusive of both days the student named. `created_at` is a timestamp, so
        # the upper bound has to be the end of that day rather than its midnight,
        # or a lecture taught on the last day of the window drops out.
        .where(func.date(Lecture.created_at) >= window_start)
        .where(func.date(Lecture.created_at) <= window_end)
        .order_by(Lecture.created_at)
    ).all()

    visible = [(lecture, note) for lecture, note in rows
               if (user.role == UserRole.TEACHER and not approved_only)
               or note.status == NoteStatus.APPROVED]

    # Which lectures already have a spoken lecture written, and how many flashcards
    # exist, so the plan can say what starts instantly and what needs a moment.
    note_ids = [note.id for _, note in visible]
    scripted: set[UUID] = set()
    if note_ids:
        scripted = set(db.scalars(
            select(NoteLectureScript.note_id)
            .where(NoteLectureScript.note_id.in_(note_ids))
        ).all())

    lecture_ids = [lecture.id for lecture, _ in visible]
    counts: dict[UUID, int] = {}
    if lecture_ids:
        counts = {
            lecture_id: total
            for lecture_id, total in db.execute(
                select(Flashcard.lecture_id, func.count(Flashcard.id))
                # This student's own cards. Another student's deck is not theirs to
                # see and not a fact about their preparation.
                .where(Flashcard.user_id == user.id,
                       Flashcard.lecture_id.in_(lecture_ids))
                .group_by(Flashcard.lecture_id)
            ).all()
        }

    plan = build_catchup(
        course_id,
        [lecture_payload(lecture, note, note.id in scripted,
                         counts.get(lecture.id, 0))
         for lecture, note in visible],
        window_start, window_end,
    )
    withheld = len(rows) - len(visible)
    if withheld:
        plan["basis"] += (
            f" {withheld} lecture note(s) from these dates are not approved yet, so "
            "they are not shown."
        )
    return plan
