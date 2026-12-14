"""A passage of a note a student marked, in their own copy of it.

A bookmark is a pointer and deliberately keeps no copy. A highlight cannot work that
way: the thing the student marked *is* a fragment of text, and a highlight that stored
only coordinates would show nothing once the note changed under it. So `quote` holds the
words as they stood when they were marked.

That makes this the one place where a piece of a note is duplicated outside the note,
and the access rules therefore matter more, not less:

* A highlight belongs to one student. Nothing here is shared, and the read path filters
  on `user_id` before anything else — a highlight is a student's own reading, not
  classroom material.
* Reading one still re-checks the note. If the student leaves the course, or the note is
  withdrawn, the highlight stops being served even though its text is sitting here.
* `anchor` names an element of the note, validated against `anchor_targets` exactly as a
  lecture beat is, so a highlight can never point at an element the note does not have.

Offsets are the renderer's business, not this table's. `anchor_targets` joins a section's
heading and explanation into one string while the page renders them as separate elements,
so a character offset means something different on each side. The frontend computes
offsets against what it drew and re-verifies `quote` against them on read; a highlight
whose quote no longer matches is shown as orphaned rather than silently moved to whatever
words now sit at those numbers. Highlighting the wrong sentence is worse than admitting
the notes changed.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base

# What a student can mark a passage as. Kept small and named for what a student
# means by it, rather than offering a palette nobody has a use for.
IMPORTANT = "important"
UNSURE = "unsure"
EXAM = "exam"
HIGHLIGHT_KINDS = (IMPORTANT, UNSURE, EXAM)

# The longest passage that can be marked. A student highlighting a paragraph is
# ordinary; one highlighting a whole note is making a copy, and the note already
# exists.
MAX_QUOTE = 2000
# Per student per note. Far past any real reading, and it stops a loop in a client
# from filling the table.
MAX_PER_NOTE = 200


class NoteHighlight(Base):
    __tablename__ = "note_highlights"

    __table_args__ = (
        CheckConstraint("kind IN ('important', 'unsure', 'exam')",
                        name="ck_note_highlights_kind"),
        CheckConstraint("start_offset >= 0 AND end_offset > start_offset",
                        name="ck_note_highlights_range"),
        CheckConstraint(f"char_length(quote) BETWEEN 1 AND {MAX_QUOTE}",
                        name="ck_note_highlights_quote"),
        # The read path is always "this student, this note", and the list is drawn
        # in the order the passages appear rather than the order they were made.
        Index("ix_note_highlights_owner_note", "user_id", "note_id"),
        Index("ix_note_highlights_note", "note_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("notes.id", ondelete="CASCADE"), nullable=False,
    )
    # Carried so a student's highlights can be listed and permission-checked by
    # course without loading every note first.
    course_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"), index=True,
    )

    # Which element of the note, in the scheme `anchor_targets` defines.
    anchor: Mapped[str] = mapped_column(String(80), nullable=False)
    # Where within that element's rendered text. The renderer's coordinates.
    start_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    end_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    # The words themselves, as they stood when marked. What makes a drifted
    # highlight detectable instead of silently wrong.
    quote: Mapped[str] = mapped_column(Text, nullable=False)

    kind: Mapped[str] = mapped_column(String(16), nullable=False, default=IMPORTANT)
    # The student's own words about it. Optional: most highlights are just a mark.
    note: Mapped[str | None] = mapped_column(Text)

    # The note's `updated_at` when this was made, so "these notes changed after you
    # marked this" can be said without guessing.
    note_revision: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
        nullable=False,
    )
