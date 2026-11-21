"""A stored lecture script for one set of notes.

Generating a script costs a model call over the whole note, so it is written once and
reused. It is keyed to the note and stamped with the note's `updated_at` at the time of
writing: if the note is edited afterwards the script is **stale**, and the player says so
rather than narrating prose that is no longer on the page.

The script is derived content. Deleting every row costs nothing but the regeneration, and
no student work lives here.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


class NoteLectureScript(Base):
    __tablename__ = "note_lecture_scripts"

    __table_args__ = (
        # One script per note per style, so a student who prefers worked examples and
        # one who wants exam framing can each have their own without a second table.
        UniqueConstraint("note_id", "style", "language",
                         name="uq_note_lecture_scripts_note_style"),
        Index("ix_note_lecture_scripts_note", "note_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)

    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Which explanation style this script was written in.
    style: Mapped[str] = mapped_column(String(20), nullable=False, default="detailed")

    # The language the teacher speaks in. The note itself is unchanged: a student
    # can read English notes while hearing them explained in Hindi, which is what a
    # bilingual classroom actually sounds like.
    language: Mapped[str] = mapped_column(String(12), nullable=False,
                                          default="en-IN")

    # The note's `updated_at` when this was written. Compared on read to decide
    # staleness; never used to rewrite the note.
    note_revision: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                    nullable=False)

    opening: Mapped[str] = mapped_column(Text, nullable=False)
    closing: Mapped[str | None] = mapped_column(Text)
    # The validated chapters and beats, each anchored to an element of the note.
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
