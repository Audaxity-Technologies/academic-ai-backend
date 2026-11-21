"""A record that someone raised a delivery concern with a colleague.

Its own table rather than a `student_notifications` row, for three reasons that all
matter. The audience is staff, and that table's delivery is filtered by student
notification preferences. The semantics are different: a student notification is an
event, while this is one person's note to another about a course. And it needs to be
auditable in a way a notification is not — who raised what, about which course, when,
and what they said.

The audit trail is the point as much as the message is. A head of department who has
already raised a backlog twice should be able to see that before raising it a third
time, and a teacher should be able to see exactly what was said about their course and
by whom. Both of those need history, which a dismissible notification does not keep.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import (
    Date, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base

# What the nudge is about. These mirror the flag codes in delivery_health_service, so
# a nudge can always be traced back to the finding that prompted it.
NUDGE_REASONS = (
    "unpublished_backlog",
    "silent",
    "behind_syllabus",
    "no_syllabus",
    "no_lectures",
    "other",
)


class DeliveryNudge(Base):
    """One concern raised about one course, by one person, on one day."""

    __tablename__ = "delivery_nudges"

    __table_args__ = (
        # One nudge per course, per reason, per person, per day. Deliberately not a
        # rate limit with a timer: the thing worth preventing is the same concern
        # being sent twice by accident — a double-clicked button, a re-submitted
        # form — not someone chasing the same problem again next week, which is
        # legitimate and should be recorded as a separate event.
        UniqueConstraint("course_id", "reason", "raised_by", "raised_on",
                         name="uq_delivery_nudges_daily"),
        Index("ix_delivery_nudges_teacher", "teacher_id", "created_at"),
        Index("ix_delivery_nudges_institution", "institution_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    institution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False)
    course_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False, index=True)

    # Who it is for, and who sent it. Both kept even if the row's course is renamed
    # or reassigned, because the record is about what was said at the time.
    teacher_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False)
    raised_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False)

    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    # What the dashboard said at the moment it was raised, in words. Kept so the
    # record still makes sense after the problem is fixed and the numbers change —
    # otherwise an old nudge reads as unfounded.
    finding: Mapped[str | None] = mapped_column(Text)
    # Anything the sender added themselves.
    message: Mapped[str | None] = mapped_column(Text)

    # The sender's own calendar day, for the one-per-day rule. A real date column,
    # and stored separately from `created_at`, so the uniqueness constraint does not
    # depend on a timezone conversion at query time — an HOD in Delhi clicking at
    # 00:30 has started a new day even though UTC has not.
    raised_on: Mapped[date] = mapped_column(Date, nullable=False)

    # When the teacher saw it. Null means not yet, which is a fact an HOD may act on
    # and so is worth keeping rather than discarding on read.
    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
