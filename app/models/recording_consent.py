"""Who was told that a class is recorded, and what they said about it.

This platform turns a classroom into a recording, a transcript, and a set of
notes that a model has read. In a school or a coaching centre, that classroom is
full of children. Until now a teacher pressed **Start recording** and the room
was captured, and nobody — not the students, not their guardians — was asked or
even told.

India's DPDP Act requires verifiable consent for processing personal data, and
*verifiable parental consent* where the person is a child. A product that cannot
show who was informed and when cannot be bought by a school, however good its
notes are.

## What is recorded here, and what is honestly possible

Two separate records, because they answer two different questions.

**The teacher's acknowledgement** is per course, and it gates recording: until a
teacher confirms the class has been told what is captured and why, no lecture can
be submitted for that course. It is the institution's own statement that it did
the informing.

**The student's answer** is per person per course. It is a real answer — granted,
declined or later withdrawn — and for anyone marked as a minor it carries the
guardian's address, because a child's own click is not consent in law.

One honest limitation, stated here rather than hidden in a privacy page: a
microphone in a room records the room. A student who declines cannot be
acoustically removed from a recording of the class they are sitting in. What a
decline *does* mean is recorded and actionable — the teacher is told, so the
institution can do the thing software cannot: move the student, stop recording
that class, or settle it with the family. Pretending a toggle solves it would be
the kind of false claim the rest of this system is careful never to make.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, Text, func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base

CONSENT_GRANTED = "granted"
CONSENT_DECLINED = "declined"
CONSENT_WITHDRAWN = "withdrawn"

CONSENT_DECISIONS = (CONSENT_GRANTED, CONSENT_DECLINED, CONSENT_WITHDRAWN)


class CourseRecordingNotice(Base):
    """A teacher's confirmation that this course's class has been told.

    One per course. Recording is refused until it exists, which is the only way
    the obligation is more than a sentence in a document nobody reads.
    """

    __tablename__ = "course_recording_notices"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    course_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False, unique=True)
    acknowledged_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False)
    # The wording shown at the moment it was acknowledged. Kept verbatim because
    # the record has to mean something after the text on the page is rewritten —
    # the same reason a delivery concern keeps the dashboard's own words.
    notice_text: Mapped[str] = mapped_column(Text, nullable=False)
    acknowledged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)


class RecordingConsent(Base):
    """One student's answer, for one course."""

    __tablename__ = "recording_consents"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    course_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    # Declared by the student (or by the institution on their behalf). Not
    # inferred from anything: a date of birth the platform never asked for
    # cannot be guessed, and guessing wrong is the expensive direction.
    is_minor: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Required when `is_minor`. A child's own click is not consent in law.
    guardian_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    guardian_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    # Withdrawal is a right, not an edit: the earlier answer is not overwritten
    # silently. The row keeps its history by moving to `withdrawn` with a time.
    withdrawn_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "decision IN " + str(CONSENT_DECISIONS),
            name="ck_recording_consents_decision"),
        # A minor's row is not consent until a guardian is named. Enforced in the
        # database as well as the model, because a CHECK that lives only in the
        # ORM is invisible to the database — this project has been bitten by that.
        CheckConstraint(
            "is_minor = false OR guardian_email IS NOT NULL",
            name="ck_recording_consents_guardian_for_minor"),
        Index("uq_recording_consents_person_course", "course_id", "user_id",
              unique=True),
        Index("ix_recording_consents_course_id", "course_id"),
    )
