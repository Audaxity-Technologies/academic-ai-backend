import uuid
from datetime import date as dt_date
from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base


course_students = Table(
    "course_students",
    Base.metadata,
    Column(
        "course_id",
        UUID(as_uuid=True),
        ForeignKey("courses.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "student_id",
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)
Index("ix_course_students_student_id", course_students.c.student_id)


class Course(Base):
    __tablename__ = "courses"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    # Not globally unique. Every Indian university uses the same AICTE-style
    # codes, so a platform-wide unique index meant the second institution to
    # sign up could not create BCSE204L, CSE1001 or MAT1011 — the code was
    # already taken by a stranger, and the refusal said only "Course code
    # already exists". Uniqueness belongs inside an institution, and for a
    # teacher working outside one, inside their own set of courses. Both are
    # partial unique indexes in the migration, because a composite index on
    # (institution_id, code) would treat NULL institutions as all distinct.
    code: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        index=True,
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    teacher_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    # Which grade, batch or semester this course belongs to. Optional: a course without
    # one is as valid as it was before academic contexts existed.
    academic_context_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("academic_contexts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # The institutional bridge. Both optional, because a standalone course that belongs
    # to no institution is still a valid course and every existing one is exactly that.
    # These two columns are the whole connection between the institutional hierarchy and
    # the academic engine: no parallel course, lecture, syllabus or mastery model exists.
    institution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("institutions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Which grade, batch, section or semester group this course is delivered to.
    academic_group_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("academic_groups.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
    )

    # How this course is actually delivered. Every column is nullable because every
    # course that existed before the teaching planner has none of them, and a course
    # without a timetable is still a course: it simply cannot be planned automatically
    # until the teacher fills these in.
    #
    # `semester` is free text on purpose. "Semester 3", "2026-27 Odd", "Class X" and
    # "Batch B" are all things institutions actually write, and an enum would reject
    # most of them.
    semester: Mapped[str | None] = mapped_column(String(80), nullable=True)
    department: Mapped[str | None] = mapped_column(String(150), nullable=True)
    start_date: Mapped[dt_date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[dt_date | None] = mapped_column(Date, nullable=True)
    # The timetable the planner schedules against: how often the class meets and for
    # how long. Validated in the schema, and bounded here as well so a direct write
    # cannot produce a course that claims forty classes a week.
    classes_per_week: Mapped[int | None] = mapped_column(Integer, nullable=True)
    class_duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    teacher = relationship(
        "User",
        back_populates="courses",
    )
    academic_context = relationship(
        "AcademicContext",
        back_populates="courses",
    )
    students = relationship(
        "User",
        secondary=course_students,
        back_populates="enrolled_courses",
    )
    syllabus_topics = relationship(
        "SyllabusTopic",
        back_populates="course",
        cascade="all, delete-orphan",
    )
    syllabus_documents = relationship(
        "SyllabusDocument",
        back_populates="course",
        cascade="all, delete-orphan",
    )
    lectures = relationship(
        "Lecture",
        back_populates="course",
        cascade="all, delete-orphan",
    )
    teaching_plans = relationship(
        "TeachingPlan",
        back_populates="course",
        cascade="all, delete-orphan",
    )
