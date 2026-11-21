"""Something that happened which a student asked to hear about.

Replaces the placeholder notification router, which returned an empty list to anyone who
asked, with no authentication and no storage.

A notification belongs to exactly one student and is only ever read by that student. It
is created from an event that has already happened — a note approved, a result recorded,
a revision falling due — so it states a fact rather than a prediction, and it carries the
route to the thing it is about rather than a copy of it. Opening that route re-checks
permission, so a notification about material later withdrawn leads nowhere rather than
leaking it.

Each kind is matched to a preference on `student_profiles`, and a student who turned a
kind off is not given rows of it to ignore.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base

NOTE_APPROVED = "note_approved"
LECTURE_ADDED = "lecture_added"
REVISION_DUE = "revision_due"
STUDY_PLAN_REMINDER = "study_plan_reminder"
ASSESSMENT_RESULT = "assessment_result"
EXAM_APPROACHING = "exam_approaching"
NOTIFICATION_KINDS = (NOTE_APPROVED, LECTURE_ADDED, REVISION_DUE,
                      STUDY_PLAN_REMINDER, ASSESSMENT_RESULT, EXAM_APPROACHING)

# Which preference silences which kind. A kind absent here is always delivered.
KIND_PREFERENCES = {
    NOTE_APPROVED: "material_notifications",
    LECTURE_ADDED: "material_notifications",
    REVISION_DUE: "revision_reminders",
    STUDY_PLAN_REMINDER: "study_reminders",
    ASSESSMENT_RESULT: "result_notifications",
    EXAM_APPROACHING: "study_reminders",
}


class StudentNotification(Base):
    __tablename__ = "student_notifications"

    __table_args__ = (
        # The same event never reaches the same student twice, which is what makes
        # delivery safe to retry.
        UniqueConstraint("user_id", "kind", "event_key",
                         name="uq_student_notifications_event"),
        CheckConstraint(
            "kind IN ('note_approved', 'lecture_added', 'revision_due', "
            "'study_plan_reminder', 'assessment_result', 'exam_approaching')",
            name="ck_student_notifications_kind",
        ),
        Index("ix_student_notifications_owner_unread", "user_id", "read_at",
              "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    course_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"), index=True,
    )

    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # Identifies the event this is about, so re-running delivery inserts nothing new.
    event_key: Mapped[str] = mapped_column(String(200), nullable=False)

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    # A route inside the application, not a copy of the material it points at.
    link: Mapped[str | None] = mapped_column(String(500))
    details: Mapped[dict | None] = mapped_column(JSONB)

    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
