"""Domain models for academic hierarchy, campuses, departments, cohorts, and scoped roles.

Phase 2 of Institutional Architecture: Flexible Academic Hierarchy & Organisational Structure.
Supports Schools, Coaching Institutes, and Colleges without creating separate products.
"""
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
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

# Status definitions
STATUS_ACTIVE = "active"
STATUS_INACTIVE = "inactive"
STATUS_ARCHIVED = "archived"
STATUS_PLANNED = "planned"
STATUS_COMPLETED = "completed"

# Term types
TERM_TYPE_SEMESTER = "semester"
TERM_TYPE_TRIMESTER = "trimester"
TERM_TYPE_QUARTER = "quarter"
TERM_TYPE_CYCLE = "cycle"
TERM_TYPE_CUSTOM = "custom"
TERM_TYPES = (
    TERM_TYPE_SEMESTER,
    TERM_TYPE_TRIMESTER,
    TERM_TYPE_QUARTER,
    TERM_TYPE_CYCLE,
    TERM_TYPE_CUSTOM,
)

# Scoped roles
ROLE_ACADEMIC_DIRECTOR = "academic_director"
ROLE_CAMPUS_ADMIN = "campus_admin"
ROLE_DEPARTMENT_HEAD = "department_head"
ROLE_ACADEMIC_COORDINATOR = "academic_coordinator"
SCOPED_ROLES = (
    ROLE_ACADEMIC_DIRECTOR,
    ROLE_CAMPUS_ADMIN,
    ROLE_DEPARTMENT_HEAD,
    ROLE_ACADEMIC_COORDINATOR,
)

# Role assignment scopes
SCOPE_INSTITUTION = "institution"
SCOPE_CAMPUS = "campus"
SCOPE_DEPARTMENT = "department"
SCOPE_GROUP = "group"
ASSIGNMENT_SCOPES = (
    SCOPE_INSTITUTION,
    SCOPE_CAMPUS,
    SCOPE_DEPARTMENT,
    SCOPE_GROUP,
)


class Campus(Base):
    """Physical or operational branch of an educational institution."""

    __tablename__ = "campuses"

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'inactive', 'archived')",
            name="ck_campuses_status",
        ),
        UniqueConstraint("institution_id", "name", name="uq_campuses_inst_name"),
        Index("ix_campuses_institution_id", "institution_id"),
        Index("ix_campuses_inst_status", "institution_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    institution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    code: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    address: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    timezone: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=STATUS_ACTIVE,
    )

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

    institution = relationship("Institution")
    departments = relationship("Department", back_populates="campus")
    groups = relationship("AcademicGroup", back_populates="campus")


class Department(Base):
    """Academic or administrative division within an institution (e.g. Science, Computer Science)."""

    __tablename__ = "departments"

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'inactive', 'archived')",
            name="ck_departments_status",
        ),
        Index("ix_departments_institution_id", "institution_id"),
        Index("ix_departments_campus_id", "campus_id"),
        Index("ix_departments_inst_status", "institution_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    institution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False,
    )

    campus_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("campuses.id", ondelete="SET NULL"),
        nullable=True,
    )

    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    code: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=STATUS_ACTIVE,
    )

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

    institution = relationship("Institution")
    campus = relationship("Campus", back_populates="departments")
    groups = relationship("AcademicGroup", back_populates="department")


class AcademicYear(Base):
    """Operational academic calendar year or cycle."""

    __tablename__ = "academic_years"

    __table_args__ = (
        CheckConstraint("start_date < end_date", name="ck_academic_years_dates"),
        CheckConstraint(
            "status IN ('planned', 'active', 'completed', 'archived')",
            name="ck_academic_years_status",
        ),
        UniqueConstraint("institution_id", "name", name="uq_academic_years_inst_name"),
        Index("ix_academic_years_institution_id", "institution_id"),
        Index("ix_academic_years_inst_status", "institution_id", "status"),
        # NOTE: The partial unique index enforcing at-most-one is_current=True per institution
        # is defined in the Postgres migration (g39d5e6b0c24). It cannot be expressed as a
        # portable SQLAlchemy Index because SQLite does not support partial WHERE clauses.
        # The service layer enforces this invariant via unset_all_current_years() instead.
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    institution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    code: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    start_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
    )

    end_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=STATUS_PLANNED,
    )

    is_current: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )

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

    institution = relationship("Institution")
    terms = relationship(
        "AcademicTerm",
        back_populates="academic_year",
        cascade="all, delete-orphan",
        order_by="AcademicTerm.sequence_number",
    )
    groups = relationship("AcademicGroup", back_populates="academic_year")


class AcademicTerm(Base):
    """Sub-period within an academic year (Semester, Trimester, Quarter, Cycle, Phase)."""

    __tablename__ = "academic_terms"

    __table_args__ = (
        CheckConstraint("start_date < end_date", name="ck_academic_terms_dates"),
        CheckConstraint("sequence_number >= 1", name="ck_academic_terms_seq"),
        CheckConstraint(
            "status IN ('planned', 'active', 'completed', 'archived')",
            name="ck_academic_terms_status",
        ),
        CheckConstraint(
            "term_type IN ('semester', 'trimester', 'quarter', 'cycle', 'custom')",
            name="ck_academic_terms_type",
        ),
        UniqueConstraint("academic_year_id", "name", name="uq_academic_terms_year_name"),
        UniqueConstraint("academic_year_id", "sequence_number", name="uq_academic_terms_year_seq"),
        Index("ix_academic_terms_institution_id", "institution_id"),
        Index("ix_academic_terms_academic_year_id", "academic_year_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    institution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False,
    )

    academic_year_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("academic_years.id", ondelete="CASCADE"),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    code: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    term_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default=TERM_TYPE_SEMESTER,
    )

    sequence_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
    )

    start_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
    )

    end_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=STATUS_PLANNED,
    )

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

    institution = relationship("Institution")
    academic_year = relationship("AcademicYear", back_populates="terms")
    groups = relationship("AcademicGroup", back_populates="academic_term")


class AcademicGroup(Base):
    """Polymorphic cohort container: School Grade/Section, Coaching Programme/Batch, College Semester/Section.

    Supports arbitrary hierarchical nesting via parent_group_id self-reference.
    """

    __tablename__ = "academic_groups"

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'inactive', 'archived')",
            name="ck_academic_groups_status",
        ),
        CheckConstraint(
            "capacity IS NULL OR capacity >= 1",
            name="ck_academic_groups_capacity",
        ),
        Index("ix_academic_groups_institution_id", "institution_id"),
        Index("ix_academic_groups_parent_id", "parent_group_id"),
        Index("ix_academic_groups_campus_id", "campus_id"),
        Index("ix_academic_groups_dept_id", "department_id"),
        Index("ix_academic_groups_year_id", "academic_year_id"),
        Index("ix_academic_groups_term_id", "academic_term_id"),
        Index("ix_academic_groups_type", "institution_id", "group_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    institution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False,
    )

    campus_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("campuses.id", ondelete="SET NULL"),
        nullable=True,
    )

    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("departments.id", ondelete="SET NULL"),
        nullable=True,
    )

    academic_year_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("academic_years.id", ondelete="SET NULL"),
        nullable=True,
    )

    academic_term_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("academic_terms.id", ondelete="SET NULL"),
        nullable=True,
    )

    parent_group_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("academic_groups.id", ondelete="SET NULL"),
        nullable=True,
    )

    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    code: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    group_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    capacity: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=STATUS_ACTIVE,
    )

    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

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

    institution = relationship("Institution")
    campus = relationship("Campus", back_populates="groups")
    department = relationship("Department", back_populates="groups")
    academic_year = relationship("AcademicYear", back_populates="groups")
    academic_term = relationship("AcademicTerm", back_populates="groups")

    parent = relationship("AcademicGroup", remote_side=[id], back_populates="children")
    children = relationship("AcademicGroup", back_populates="parent")


class InstitutionRoleAssignment(Base):
    """Granular, scoped role assignment granting campus-, department-, or group-level privileges."""

    __tablename__ = "institution_role_assignments"

    __table_args__ = (
        CheckConstraint(
            "role IN ('academic_director', 'campus_admin', 'department_head', 'academic_coordinator')",
            name="ck_role_assignments_role",
        ),
        CheckConstraint(
            "scope_type IN ('institution', 'campus', 'department', 'group')",
            name="ck_role_assignments_scope_type",
        ),
        CheckConstraint(
            "status IN ('active', 'revoked')",
            name="ck_role_assignments_status",
        ),
        Index("ix_role_assignments_inst_user", "institution_id", "user_id"),
        Index("ix_role_assignments_membership", "membership_id"),
        Index("ix_role_assignments_campus", "campus_id"),
        Index("ix_role_assignments_dept", "department_id"),
        Index("ix_role_assignments_group", "academic_group_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    institution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False,
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("institution_memberships.id", ondelete="CASCADE"),
        nullable=False,
    )

    role: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    scope_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    campus_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("campuses.id", ondelete="CASCADE"),
        nullable=True,
    )

    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("departments.id", ondelete="CASCADE"),
        nullable=True,
    )

    academic_group_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("academic_groups.id", ondelete="CASCADE"),
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=STATUS_ACTIVE,
    )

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

    institution = relationship("Institution")
    user = relationship("User")
    membership = relationship("InstitutionMembership")
    campus = relationship("Campus")
    department = relationship("Department")
    academic_group = relationship("AcademicGroup")
