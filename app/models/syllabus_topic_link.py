import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, DateTime, Float, ForeignKey, Index, String, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base


class SyllabusTopicLink(Base):
    """Carries a topic's identity from a superseded syllabus version into a newer one.

    Confirming a version creates fresh topic rows with fresh UUIDs, so student work
    recorded against the old UUIDs would otherwise look unrelated to the new syllabus.
    A link records the successor the system found for a previous topic. Nothing is
    rewritten: student rows keep their original topic UUIDs and these links resolve
    them at read time.
    """

    __tablename__ = "syllabus_topic_links"

    __table_args__ = (
        UniqueConstraint("previous_topic_id", "current_topic_id",
                         name="uq_syllabus_topic_links_pair"),
        CheckConstraint("previous_topic_id <> current_topic_id",
                        name="ck_syllabus_topic_links_distinct"),
        CheckConstraint("similarity >= 0 AND similarity <= 1",
                        name="ck_syllabus_topic_links_similarity"),
        Index("ix_syllabus_topic_links_course_previous", "course_id", "previous_topic_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
    )

    course_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    previous_topic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("syllabus_topics.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    current_topic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("syllabus_topics.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # How the successor was identified: an identical title, or nearest embedding.
    method: Mapped[str] = mapped_column(String(20), nullable=False)

    similarity: Mapped[float] = mapped_column(Float, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )

    previous_topic = relationship("SyllabusTopic", foreign_keys=[previous_topic_id])
    current_topic = relationship("SyllabusTopic", foreign_keys=[current_topic_id])
