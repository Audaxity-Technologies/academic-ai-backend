"""The teaching plan: how a confirmed syllabus becomes a class-by-class schedule.

Four tables, and the reason each one is separate:

`teaching_plans` is the proposal. It is versioned and starts as a draft, because an
AI-proposed schedule is not the official schedule until the teacher says so. The
basis of the estimate is stored with the plan, so a teacher reading it six weeks
later can still see which hours came from the syllabus and which were guessed.

`planned_classes` is one session. It carries its own duration and date rather than
deriving them from the course, so a teacher can lengthen one class or move it past a
holiday without the rest of the plan shifting underneath them.

`planned_class_topics` links a session to the syllabus topics it is meant to cover.
Separate from `planned_classes` because the link is the part the teacher edits most:
dragging a topic to the next class must not rewrite the class. `source` records
whether the allocation was proposed or chosen by a person.

`class_materials` holds generated teaching material, one current row per class per
kind. Generation is slow and fails, so the row exists before the content does and
carries its own status, error and attempt token: the same pattern the syllabus
parser already uses, for the same reason.

Nothing here is required for a course to work. A course with no plan behaves exactly
as it did before this module existed.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

PLAN_DRAFT = "draft"
PLAN_APPROVED = "approved"
PLAN_SUPERSEDED = "superseded"
PLAN_STATUSES = (PLAN_DRAFT, PLAN_APPROVED, PLAN_SUPERSEDED)

# How the allocation was produced. Recorded because a teacher is entitled to know
# whether a model or a fallback loop decided the order of their course.
SOURCE_AI = "ai"
SOURCE_DETERMINISTIC = "deterministic"
SOURCE_TEACHER = "teacher"
PLAN_SOURCES = (SOURCE_AI, SOURCE_DETERMINISTIC, SOURCE_TEACHER)

KIND_LECTURE = "lecture"
KIND_REVISION = "revision"
KIND_ASSESSMENT = "assessment"
KIND_BUFFER = "buffer"
CLASS_KINDS = (KIND_LECTURE, KIND_REVISION, KIND_ASSESSMENT, KIND_BUFFER)

CLASS_PLANNED = "planned"
CLASS_COMPLETED = "completed"
CLASS_CANCELLED = "cancelled"
CLASS_STATUSES = (CLASS_PLANNED, CLASS_COMPLETED, CLASS_CANCELLED)

MATERIAL_KINDS = (
    # The detailed teacher-facing document, rendered to PDF. First because it is the
    # one a teacher actually teaches from.
    "teaching_pdf",
    "notes",
    "ppt",
    "examples",
    "practice",
    "activities",
    "recap",
    "assignment",
)

MATERIAL_PENDING = "pending"
MATERIAL_GENERATING = "generating"
MATERIAL_READY = "ready"
MATERIAL_FAILED = "failed"
MATERIAL_STATUSES = (
    MATERIAL_PENDING,
    MATERIAL_GENERATING,
    MATERIAL_READY,
    MATERIAL_FAILED,
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


class TeachingPlan(Base):
    __tablename__ = "teaching_plans"
    __table_args__ = (
        UniqueConstraint("course_id", "version", name="uq_teaching_plan_course_version"),
        # One approved plan per course. A course may hold any number of drafts while a
        # teacher is deciding, but only one schedule can be the official one.
        #
        # The predicate is declared for SQLite as well as PostgreSQL. Without
        # `sqlite_where` the dialect drops the WHERE clause and builds a plain unique
        # index on course_id, which silently becomes "one plan per course" — so the
        # test suite, which runs on SQLite, would reject a second draft that
        # PostgreSQL accepts. Stating both keeps the constraint the same everywhere
        # instead of leaving a difference that only shows up in production.
        Index(
            "uq_teaching_plan_approved_course",
            "course_id",
            unique=True,
            postgresql_where=text("status = 'approved'"),
            sqlite_where=text("status = 'approved'"),
        ),
        CheckConstraint(_in("status", PLAN_STATUSES), name="ck_teaching_plan_status"),
        CheckConstraint(_in("source", PLAN_SOURCES), name="ck_teaching_plan_source"),
        CheckConstraint(
            "status <> 'approved' OR approved_at IS NOT NULL",
            name="ck_teaching_plan_approved_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Which syllabus version this plan was built from. SET NULL rather than CASCADE: a
    # teacher who uploads a new syllabus should not silently lose the schedule they are
    # teaching from this week.
    syllabus_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("syllabus_documents.id", ondelete="SET NULL"),
    )

    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=PLAN_DRAFT)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default=SOURCE_AI)

    # Plain sentences shown to the teacher above the plan, e.g. "No official teaching
    # hours were found in the syllabus, so every duration here is an estimate."
    assumptions: Mapped[list | None] = mapped_column(JSONB)
    # Machine-readable provenance: model, provider, whether official hours were found,
    # the minutes budget, and how many slots the calendar allowed.
    basis: Mapped[dict | None] = mapped_column(JSONB)

    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    course = relationship("Course", back_populates="teaching_plans")
    classes = relationship(
        "PlannedClass",
        back_populates="plan",
        cascade="all, delete-orphan",
        order_by="PlannedClass.sequence",
    )


class PlannedClass(Base):
    __tablename__ = "planned_classes"
    __table_args__ = (
        UniqueConstraint(
            "teaching_plan_id", "sequence", name="uq_planned_class_sequence"
        ),
        CheckConstraint(_in("kind", CLASS_KINDS), name="ck_planned_class_kind"),
        CheckConstraint(_in("status", CLASS_STATUSES), name="ck_planned_class_status"),
        CheckConstraint(
            "duration_minutes BETWEEN 10 AND 600", name="ck_planned_class_duration"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    teaching_plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("teaching_plans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default=KIND_LECTURE)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=CLASS_PLANNED
    )

    scheduled_on: Mapped[date | None] = mapped_column(Date)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)

    objectives: Mapped[list | None] = mapped_column(JSONB)
    # Short guidance for the teacher about this session: what to emphasise, what the
    # class is expected to be able to do afterwards. Not the generated notes, which are
    # a `class_materials` row.
    teaching_notes: Mapped[str | None] = mapped_column(Text)

    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    plan = relationship("TeachingPlan", back_populates="classes")
    topics = relationship(
        "PlannedClassTopic",
        back_populates="planned_class",
        cascade="all, delete-orphan",
        order_by="PlannedClassTopic.position",
    )
    materials = relationship(
        "ClassMaterial", back_populates="planned_class", cascade="all, delete-orphan"
    )
    lectures = relationship("Lecture", back_populates="planned_class")


class PlannedClassTopic(Base):
    __tablename__ = "planned_class_topics"
    __table_args__ = (
        UniqueConstraint(
            "planned_class_id", "syllabus_topic_id", name="uq_planned_class_topic"
        ),
        CheckConstraint(
            _in("source", (SOURCE_AI, SOURCE_DETERMINISTIC, SOURCE_TEACHER)),
            name="ck_planned_class_topic_source",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    planned_class_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("planned_classes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    syllabus_topic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("syllabus_topics.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    allocated_minutes: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default=SOURCE_AI)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    planned_class = relationship("PlannedClass", back_populates="topics")
    syllabus_topic = relationship("SyllabusTopic")


class ClassMaterial(Base):
    __tablename__ = "class_materials"
    __table_args__ = (
        # One current material per kind. Regenerating replaces the row rather than
        # accumulating drafts, because a teacher opening "the PPT for class 4" means
        # the current one and nothing else.
        UniqueConstraint("planned_class_id", "kind", name="uq_class_material_kind"),
        CheckConstraint(_in("kind", MATERIAL_KINDS), name="ck_class_material_kind"),
        CheckConstraint(
            _in("status", MATERIAL_STATUSES), name="ck_class_material_status"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    planned_class_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("planned_classes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=MATERIAL_PENDING
    )

    content: Mapped[dict | None] = mapped_column(JSONB)
    file_path: Mapped[str | None] = mapped_column(String(1000))
    error: Mapped[str | None] = mapped_column(Text)

    # Guards against two concurrent generations of the same material writing over each
    # other: a run only publishes if it still owns the attempt token it claimed.
    attempt: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    # Provenance, so a teacher who finds a bad slide can tell which model wrote it and
    # a developer can tell which prompt version produced it.
    model: Mapped[str | None] = mapped_column(String(120))
    provider: Mapped[str | None] = mapped_column(String(40))
    prompt_version: Mapped[str | None] = mapped_column(String(40))

    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    planned_class = relationship("PlannedClass", back_populates="materials")
