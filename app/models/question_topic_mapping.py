"""Which syllabus topic a stored question is about, and who decided that.

Practice questions keep their `topic_id` inside the exam's JSONB payload, which is what
the quiz reads and what grading relies on. That payload records no provenance: it cannot
say whether a human chose the topic or a model guessed it, and it cannot be corrected
without editing stored student work. This table sits beside it and carries the decision.

A question is identified by its source and its position in that source's question array.
Questions are written once when an exam is generated and never mutated afterwards, so the
position is stable and is already the identity grading uses when it zips questions with
feedback.

Only an `authoritative` row counts towards topic mastery. A question with no row, or with
a `provisional` or `rejected` row, stays in the quiz and is still graded; it is simply not
attributed to a topic.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String,
    UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

# Where the mapping came from.
QUIZ_METADATA = "quiz_metadata"
TEACHER_ASSIGNED = "teacher_assigned"
AI_GENERATED = "ai_generated"
TEACHER_APPROVED = "teacher_approved"
PROVENANCES = (QUIZ_METADATA, TEACHER_ASSIGNED, AI_GENERATED, TEACHER_APPROVED)

# Whether it may be believed.
AUTHORITATIVE = "authoritative"
PROVISIONAL = "provisional"
REJECTED = "rejected"
MAPPING_STATUSES = (AUTHORITATIVE, PROVISIONAL, REJECTED)

PRACTICE_EXAM = "practice_exam"
SOURCE_KINDS = (PRACTICE_EXAM,)


class QuestionTopicMapping(Base):
    __tablename__ = "question_topic_mappings"

    __table_args__ = (
        UniqueConstraint("source_kind", "source_id", "question_index",
                         name="uq_question_topic_mappings_question"),
        CheckConstraint("question_index >= 0",
                        name="ck_question_topic_mappings_index"),
        CheckConstraint("confidence >= 0 AND confidence <= 1",
                        name="ck_question_topic_mappings_confidence"),
        CheckConstraint(
            "provenance IN ('quiz_metadata', 'teacher_assigned', 'ai_generated', "
            "'teacher_approved')",
            name="ck_question_topic_mappings_provenance",
        ),
        CheckConstraint(
            "status IN ('authoritative', 'provisional', 'rejected')",
            name="ck_question_topic_mappings_status",
        ),
        # An AI guess is never authoritative on its own; a teacher has to approve it,
        # which rewrites the row as teacher_approved. Enforced in the database so no
        # future code path can promote one quietly.
        CheckConstraint(
            "provenance <> 'ai_generated' OR status <> 'authoritative'",
            name="ck_question_topic_mappings_ai_not_authoritative",
        ),
        Index("ix_question_topic_mappings_course_topic", "course_id", "topic_id"),
        Index("ix_question_topic_mappings_course_status", "course_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)

    course_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )

    # The question this is about: its source and its position in that source's array.
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False,
                                                 index=True)
    question_index: Mapped[int] = mapped_column(Integer, nullable=False)

    topic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("syllabus_topics.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )

    provenance: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=PROVISIONAL)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)

    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True,
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
        nullable=False,
    )

    topic = relationship("SyllabusTopic", foreign_keys=[topic_id])
