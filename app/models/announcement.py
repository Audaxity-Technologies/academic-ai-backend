"""What the teacher said in class that was not about the subject.

"There is a surprise test tomorrow." "Bring your lab manual on Thursday."
"The deadline has moved to Monday." None of this is in the notes, because notes
are about what was taught — and all of it is the part a student who missed the
class most needs, and the part they are least likely to be told.

It is also the part the system already has and throws away: the teacher says it
out loud, into a recording this product transcribes. Extracting it costs one
pass over a transcript that already exists.

## Why a teacher approves it

An announcement is an instruction to a class. A model that misheard "no test
tomorrow" as "a test tomorrow" would have thirty students revising all night
for nothing, and a model that invented a deadline would be worse. So nothing
reaches a student until the teacher has read it back and said yes.

That approval is also why the wording is kept exactly as extracted: the teacher
is approving *these words*, and an announcement that drifted afterwards would
carry an approval it never had. A teacher who wants different words writes them
— `source` says which happened.

## Why it has its own table

Not a note: a note is the record of what was taught, and is revised from. Not a
student notification: that table's delivery is filtered by notification
preferences, and "there is a test tomorrow" is not a preference. An
announcement is a short-lived instruction with a date attached, and it is read
by people who were not there.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint, Date, DateTime, ForeignKey, Index, String, Text, func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base

# Where the words came from. The distinction matters to the reader: a student
# treats "your teacher wrote this" and "this was heard in Tuesday's class"
# differently, and should.
SOURCE_SPOKEN = "spoken"
SOURCE_TEACHER = "teacher"
SOURCES = (SOURCE_SPOKEN, SOURCE_TEACHER)

# Waiting on the teacher, visible to the class, or thrown away. A dismissed row
# is kept rather than deleted: it is the record that the teacher saw a
# mis-heard announcement and said no, which is what stops it being extracted
# and offered again from the same transcript.
STATUS_PENDING = "pending"
STATUS_PUBLISHED = "published"
STATUS_DISMISSED = "dismissed"
STATUSES = (STATUS_PENDING, STATUS_PUBLISHED, STATUS_DISMISSED)

# What kind of thing it is, so a student can see at a glance which ones cost
# them marks if ignored. Deliberately few: a longer list is a classification
# problem nobody asked for.
KIND_TEST = "test"
KIND_BRING = "bring"
KIND_DEADLINE = "deadline"
KIND_SCHEDULE = "schedule"
KIND_OTHER = "other"
KINDS = (KIND_TEST, KIND_BRING, KIND_DEADLINE, KIND_SCHEDULE, KIND_OTHER)


class Announcement(Base):
    """One thing a class was told, waiting on the teacher or already told."""

    __tablename__ = "announcements"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    course_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False)
    # The class it was said in. Null when the teacher wrote it themselves, and
    # it is what lets a student who missed Tuesday find Tuesday's instructions.
    lecture_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("lectures.id", ondelete="CASCADE"),
        nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False,
                                      default=KIND_OTHER)
    # The announcement as it will be read. For a spoken one this is the
    # extraction, unedited, because that is what the teacher approved.
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # The teacher's own words from the transcript, kept beside the summary so
    # an approving teacher can check what they actually said rather than
    # trusting a paraphrase of themselves.
    heard: Mapped[str | None] = mapped_column(Text, nullable=True)
    # When the thing happens, where the class was told one. Null is common and
    # honest: "bring your manual" often has no date attached.
    happens_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False,
                                        default=STATUS_PENDING)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True)
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("source IN " + str(SOURCES),
                        name="ck_announcements_source"),
        CheckConstraint("status IN " + str(STATUSES),
                        name="ck_announcements_status"),
        CheckConstraint("kind IN " + str(KINDS), name="ck_announcements_kind"),
        Index("ix_announcements_course_id", "course_id"),
        Index("ix_announcements_lecture_id", "lecture_id"),
    )
