"""A student's demonstrated understanding of one syllabus topic.

This row is a materialisation, never a source of truth. Every number on it is recomputed
by replaying the authoritative attempt records — the graded answers already stored on
`practice_exams.result` — in chronological order. No student answer is copied here, and
deleting every row and recomputing reproduces the same values, which is what makes the
update engine idempotent rather than incremental.

Three different ideas are kept in three different columns and never collapsed into one:

* `demonstrated_mastery` is the highest mastery this student ever reached. It is history.
  Time never lowers it.
* estimated retention is derived at read time from `stability` and `last_attempt_at`. It
  decays, and it is never written back over the historical number.
* `next_review_at` is when the scheduler wants the topic seen again.

Lecture coverage is not an input to any of them.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

NOT_ASSESSED = "not_assessed"
INSUFFICIENT_EVIDENCE = "insufficient_evidence"
LEARNING = "learning"
DEVELOPING = "developing"
PROFICIENT = "proficient"
STRONG = "strong"
MASTERY_CATEGORIES = (
    NOT_ASSESSED, INSUFFICIENT_EVIDENCE, LEARNING, DEVELOPING, PROFICIENT, STRONG,
)


class TopicMastery(Base):
    __tablename__ = "topic_mastery"

    __table_args__ = (
        # One row per student, course, syllabus version and topic. The version is NULL
        # for the legacy manual scope, which a plain unique constraint would not
        # deduplicate, so each scope gets its own partial unique index.
        Index("uq_topic_mastery_versioned", "user_id", "course_id",
              "syllabus_document_id", "topic_id", unique=True,
              postgresql_where=text("syllabus_document_id IS NOT NULL")),
        Index("uq_topic_mastery_legacy", "user_id", "course_id", "topic_id",
              unique=True, postgresql_where=text("syllabus_document_id IS NULL")),
        Index("ix_topic_mastery_course_topic", "course_id", "topic_id"),
        Index("ix_topic_mastery_owner_due", "user_id", "course_id", "next_review_at"),
        CheckConstraint("estimated_mastery >= 0 AND estimated_mastery <= 1",
                        name="ck_topic_mastery_estimate"),
        CheckConstraint("demonstrated_mastery >= 0 AND demonstrated_mastery <= 1",
                        name="ck_topic_mastery_demonstrated"),
        CheckConstraint("confidence >= 0 AND confidence <= 1",
                        name="ck_topic_mastery_confidence"),
        CheckConstraint("attempts >= 0 AND correct >= 0 AND incorrect >= 0 "
                        "AND distinct_questions >= 0",
                        name="ck_topic_mastery_counts"),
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
    # The syllabus version this row reports against. NULL is the legacy manual scope.
    syllabus_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("syllabus_documents.id", ondelete="CASCADE"),
        nullable=True, index=True,
    )
    topic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("syllabus_topics.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )

    # Evidence counts, all from authoritatively mapped questions only.
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    correct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    incorrect: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    distinct_questions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Difficulty- and recency-weighted totals the estimate is the ratio of.
    weighted_credit: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    weighted_total: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    estimated_mastery: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    category: Mapped[str] = mapped_column(String(32), nullable=False,
                                          default=NOT_ASSESSED)

    # History. Monotonic: the highest estimate this student ever reached, and when.
    demonstrated_mastery: Mapped[float] = mapped_column(Float, nullable=False,
                                                        default=0.0)
    demonstrated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    first_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # SM-2 scheduler state, replayed with the same function the flashcards use.
    ease: Mapped[int] = mapped_column(Integer, nullable=False, default=250)
    repetitions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    interval_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_review_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # The components the category was derived from, so the number can be explained.
    evidence: Mapped[dict | None] = mapped_column(JSONB)

    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
        nullable=False,
    )

    topic = relationship("SyllabusTopic", foreign_keys=[topic_id])
