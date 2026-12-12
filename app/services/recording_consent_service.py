"""Telling a class it is recorded, and keeping what they answered.

The gate is the point. Everything else here is bookkeeping; what makes this
feature real rather than decorative is that `require_notice` refuses a recording
for a course whose class has not been told, and the recording endpoints call it
before they accept a single byte.
"""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.course import Course
from app.models.recording_consent import (
    CONSENT_DECLINED,
    CONSENT_GRANTED,
    CONSENT_WITHDRAWN,
    CourseRecordingNotice,
    RecordingConsent,
)
from app.models.user import User

# Shown to the teacher, stored verbatim with their acknowledgement, and shown to
# students in the same words. Written to be read aloud to a class in under a
# minute, because that is how it will actually be delivered.
NOTICE_TEXT = (
    "This class will be recorded. The recording is transcribed and turned into "
    "notes, which I review before any student sees them.\n\n"
    "What is kept: the audio of the class, its transcript, and the notes. The "
    "audio and transcript are deleted automatically after the retention period "
    "set by this institution; the notes stay with the course.\n\n"
    "Who can see it: the students enrolled in this course, and me. Anyone with "
    "oversight of this course can see that a class happened and whether its "
    "notes were published — not the recording itself.\n\n"
    "Every student can download everything held about them, object to being "
    "recorded, or delete their account at any time."
)

NOT_TOLD = (
    "This class has not been told it is recorded. Open the course's Recording "
    "notice, read it to the class, and confirm it — then you can record. "
    "Recording people without telling them is not something this product will "
    "do on your behalf."
)
NOT_THE_TEACHER = "Only the teacher of this course can confirm the notice."
GUARDIAN_NEEDED = (
    "A student under 18 needs a parent or guardian's email address: their own "
    "agreement is not consent for a child."
)
NOT_ENROLLED = "You are not enrolled in this course."


class RecordingConsentService:
    def __init__(self, db: Session):
        self.db = db

    def course_for(self, course_id: UUID, person: User) -> Course:
        """The course, for someone entitled to the recording notice.

        `CourseService.get_course` answers for teachers and refuses students,
        which is right for course management and wrong here: a person being
        recorded is entitled to read the notice about it, and to answer. So the
        rule is the one this feature actually needs — you teach it, or you are
        enrolled in it. Anything else is reported as missing rather than
        forbidden, so a course id cannot be probed.
        """
        course = self.db.get(Course, course_id)
        if course is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Course not found")
        if course.teacher_id == person.id:
            return course
        if any(enrolled.id == person.id for enrolled in course.students):
            return course
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Course not found")

    # -- the gate ----------------------------------------------------------

    def notice_for(self, course_id: UUID) -> CourseRecordingNotice | None:
        return self.db.scalar(
            select(CourseRecordingNotice).where(
                CourseRecordingNotice.course_id == course_id))

    def require_notice(self, course_id: UUID) -> None:
        """Refuse to record a course whose class has not been told. 409."""
        if self.notice_for(course_id) is None:
            raise HTTPException(status.HTTP_409_CONFLICT, NOT_TOLD)

    def acknowledge(self, course: Course, teacher: User) -> CourseRecordingNotice:
        """The teacher confirms the class has been told. Idempotent."""
        if course.teacher_id != teacher.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_THE_TEACHER)
        existing = self.notice_for(course.id)
        if existing is not None:
            return existing
        notice = CourseRecordingNotice(
            course_id=course.id,
            acknowledged_by_id=teacher.id,
            # Verbatim: the record has to still mean something after the wording
            # on the page is rewritten.
            notice_text=NOTICE_TEXT,
        )
        self.db.add(notice)
        self.db.commit()
        self.db.refresh(notice)
        return notice

    # -- the student's answer ---------------------------------------------

    def answer(
        self,
        course: Course,
        student: User,
        granted: bool,
        is_minor: bool = False,
        guardian_email: str | None = None,
    ) -> RecordingConsent:
        if not any(enrolled.id == student.id for enrolled in course.students):
            raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_ENROLLED)
        address = (guardian_email or "").strip().lower() or None
        if is_minor and not address:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                GUARDIAN_NEEDED)

        row = self.db.scalar(
            select(RecordingConsent).where(
                RecordingConsent.course_id == course.id,
                RecordingConsent.user_id == student.id))
        decision = CONSENT_GRANTED if granted else CONSENT_DECLINED
        now = datetime.now(UTC)
        if row is None:
            row = RecordingConsent(
                course_id=course.id, user_id=student.id, decision=decision,
                is_minor=is_minor, guardian_email=address)
            self.db.add(row)
        else:
            # Answering again replaces the answer; withdrawing is its own verb
            # below, so that a withdrawal is never mistaken for never having
            # agreed in the first place.
            row.decision = decision
            row.is_minor = is_minor
            row.guardian_email = address
            row.decided_at = now
            row.withdrawn_at = None
        self.db.commit()
        self.db.refresh(row)
        return row

    def withdraw(self, course: Course, student: User) -> RecordingConsent:
        row = self.db.scalar(
            select(RecordingConsent).where(
                RecordingConsent.course_id == course.id,
                RecordingConsent.user_id == student.id))
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND,
                                "There is nothing to withdraw for this course.")
        row.decision = CONSENT_WITHDRAWN
        row.withdrawn_at = datetime.now(UTC)
        self.db.commit()
        return row

    def mine(self, course_id: UUID, student: User) -> RecordingConsent | None:
        return self.db.scalar(
            select(RecordingConsent).where(
                RecordingConsent.course_id == course_id,
                RecordingConsent.user_id == student.id))

    # -- what the teacher needs to see ------------------------------------

    def objections(self, course_id: UUID) -> list[RecordingConsent]:
        """Students who declined or withdrew.

        A microphone records the room, so a decline cannot be honoured by the
        software. It is surfaced to the teacher instead, because the institution
        can do what the software cannot — speak to the family, move the student,
        or stop recording that class.
        """
        return list(self.db.scalars(
            select(RecordingConsent).where(
                RecordingConsent.course_id == course_id,
                RecordingConsent.decision.in_(
                    [CONSENT_DECLINED, CONSENT_WITHDRAWN]))))
