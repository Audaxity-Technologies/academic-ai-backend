"""A student's own academic situation and learning preferences.

One row per student, created on first read so a student who has set nothing still has a
coherent profile. Everything is optional: a student who has not said which grade they are
in is a student whose grade is unknown, which the interface reports as unknown rather
than guessing.

Preferences here change how material is explained and when reminders are offered. They
never change what a student is allowed to see; access is decided by enrolment and the
approval state of the material, nowhere else.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

# Explanation styles the AI tutor already understands, kept in step with
# `conversation_service.STYLES` so a preference is always a style the tutor accepts.
EXPLANATION_STYLES = ("beginner", "detailed", "exam_oriented", "example_based")


class StudentProfile(Base):
    __tablename__ = "student_profiles"

    __table_args__ = (
        CheckConstraint(
            "explanation_style IS NULL OR explanation_style IN "
            "('beginner', 'detailed', 'exam_oriented', 'example_based')",
            name="ck_student_profiles_explanation_style",
        ),
        CheckConstraint("daily_study_minutes IS NULL OR "
                        "(daily_study_minutes >= 0 AND daily_study_minutes <= 1440)",
                        name="ck_student_profiles_daily_minutes"),
    )

    # The student is the key: one profile each, and no profile belongs to two people.
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )

    academic_context_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("academic_contexts.id", ondelete="SET NULL"),
        index=True,
    )

    # Learning preferences.
    explanation_style: Mapped[str | None] = mapped_column(String(20))
    preferred_language: Mapped[str | None] = mapped_column(String(20))
    daily_study_minutes: Mapped[int | None] = mapped_column(Integer)
    study_reminders: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    revision_reminders: Mapped[bool] = mapped_column(Boolean, nullable=False,
                                                     default=True)
    result_notifications: Mapped[bool] = mapped_column(Boolean, nullable=False,
                                                       default=True)
    material_notifications: Mapped[bool] = mapped_column(Boolean, nullable=False,
                                                         default=True)

    # Accessibility choices the interface honours.
    reduce_motion: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    larger_text: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    high_contrast: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Anything a segment or a later preference needs without a migration.
    details: Mapped[dict | None] = mapped_column(JSONB)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
        nullable=False,
    )

    academic_context = relationship("AcademicContext")
