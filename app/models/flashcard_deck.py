"""A student's own grouping of their flashcards.

A deck is organisation, nothing more. It does not change what a card is, when it is due,
or how it is scheduled: the SM-2 state lives on the card and is untouched by moving it
between decks. That separation is deliberate — tidying your decks should never alter your
review schedule.

A deck belongs to one student and one course. Cards may sit in no deck at all, which is
where every existing card is, so nothing had to be sorted for the feature to arrive.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base


class FlashcardDeck(Base):
    __tablename__ = "flashcard_decks"

    __table_args__ = (
        # One student cannot have two decks of the same name in a course. Two students
        # may both have a "Normalisation" deck, and a student may reuse the name in a
        # different course.
        UniqueConstraint("user_id", "course_id", "name",
                         name="uq_flashcard_decks_name"),
        Index("ix_flashcard_decks_owner_course", "user_id", "course_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
        nullable=False,
    )

    cards = relationship("Flashcard", back_populates="deck")
