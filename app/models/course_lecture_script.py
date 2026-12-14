"""A lecture written across several notes at once, to a length the student asked for.

`NoteLectureScript` teaches one note. This teaches a *stretch* of a course: the module a
note belongs to, or everything taught up to it, delivered in the time the student has.
A student revising the night before an examination does not want eleven separate
lectures; they want half an hour on dynamic programming.

Three things make this its own table rather than columns on the per-note script.

**It belongs to no single note.** It is anchored at the note the student started from,
but it speaks from many, and its beats carry a note index as well as an anchor.

**Its identity includes the length.** Half an hour on a module and an hour on the same
module are different lectures, not the same lecture played at different speeds, so
`target_minutes` is part of what makes a script unique.

**It goes stale differently.** A per-note script is stale when its note is edited. This
one is stale when *any* of its sources is edited, or when a source appears or disappears
— a module gains a lecture, or a note is withdrawn. `sources` records what it was built
from so that can be decided without guessing.

Like the per-note script this is derived content: deleting every row costs a
regeneration and nothing else. No student work lives here.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base

# What stretch of the course a lecture covers. Named for what a student would say.
THIS_NOTE = "this"
MODULE = "module"
ALL_PREVIOUS = "all_previous"
SCOPES = (THIS_NOTE, MODULE, ALL_PREVIOUS)

# The range a student may ask for. Under five minutes is not a lecture, and over two
# hours nobody listens to in one sitting — and both ends keep a careless request from
# turning into an enormous generation.
MIN_MINUTES = 5
MAX_MINUTES = 120


class CourseLectureScript(Base):
    __tablename__ = "course_lecture_scripts"

    __table_args__ = (
        # One script per starting note, per scope, per length, per style, per language.
        UniqueConstraint("note_id", "scope", "target_minutes", "style", "language",
                         name="uq_course_lecture_scripts_request"),
        CheckConstraint(f"scope IN {SCOPES!r}", name="ck_course_lecture_scripts_scope"),
        CheckConstraint(
            f"target_minutes BETWEEN {MIN_MINUTES} AND {MAX_MINUTES}",
            name="ck_course_lecture_scripts_minutes",
        ),
        Index("ix_course_lecture_scripts_note", "note_id"),
        Index("ix_course_lecture_scripts_course", "course_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)

    # The note the student was reading when they asked. The lecture starts from here.
    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="CASCADE"), nullable=False,
    )
    # Carried so a course's scripts can be cleared without walking its notes.
    course_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False,
    )

    scope: Mapped[str] = mapped_column(String(16), nullable=False, default=MODULE)
    target_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    style: Mapped[str] = mapped_column(String(20), nullable=False, default="detailed")
    language: Mapped[str] = mapped_column(String(12), nullable=False, default="en-IN")

    # What it was built from, in teaching order:
    #   [{"note_id": str, "revision": iso8601, "title": str, "number": int}, ...]
    # The index of an entry here is the `n{i}` an anchor carries, so this list is also
    # what tells the player which note to scroll to.
    sources: Mapped[list] = mapped_column(JSONB, nullable=False)

    opening: Mapped[str] = mapped_column(Text, nullable=False)
    closing: Mapped[str | None] = mapped_column(Text)
    chapters: Mapped[list] = mapped_column(JSONB, nullable=False)

    beats: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
        nullable=False,
    )
