"""Material a student marked to come back to.

A bookmark is a pointer, never a copy. It records what was marked and where, and the
material itself stays where it lives under its own permissions: opening a bookmarked note
re-checks enrolment and the note's approval state, so a note withdrawn after being
bookmarked stops opening. That is why nothing here caches a title the student could
otherwise no longer see — the title is a label for the list, refreshed from the source
when it is read.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base

NOTE = "note"
LECTURE = "lecture"
TOPIC = "topic"
QUESTION_PAPER = "question_paper"
BOOKMARK_KINDS = (NOTE, LECTURE, TOPIC, QUESTION_PAPER)


class StudentBookmark(Base):
    __tablename__ = "student_bookmarks"

    __table_args__ = (
        UniqueConstraint("user_id", "kind", "target_id",
                         name="uq_student_bookmarks_target"),
        CheckConstraint(
            "kind IN ('note', 'lecture', 'topic', 'question_paper')",
            name="ck_student_bookmarks_kind",
        ),
        Index("ix_student_bookmarks_owner_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    # Carried so a bookmark can be filtered and permission-checked by course without
    # loading the target first.
    course_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"), index=True,
    )

    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # Not a foreign key: one column points at four different tables, and a deleted
    # target is handled by the read path, which drops a bookmark it cannot resolve.
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    # The student's own words about why they kept it.
    note: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
