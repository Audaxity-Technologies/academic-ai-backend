"""Institution, InstitutionSettings, and InstitutionMembership models.

Phase 1 of Institutional Architecture: Core multi-tenancy foundation.
Provides institution-scoped identity, settings, and membership management
while preserving global user accounts and existing course engines.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

# Institution types supported by Minutes
SCHOOL = "school"
COACHING = "coaching"
COLLEGE = "college"
INSTITUTION_TYPES = (SCHOOL, COACHING, COLLEGE)

# Institution operational statuses
STATUS_ACTIVE = "active"
STATUS_SUSPENDED = "suspended"
STATUS_ARCHIVED = "archived"
INSTITUTION_STATUSES = (STATUS_ACTIVE, STATUS_SUSPENDED, STATUS_ARCHIVED)

# Phase 1 & 2 supported membership roles
ROLE_OWNER = "owner"
ROLE_ADMINISTRATOR = "administrator"
ROLE_MEMBER = "member"
MEMBERSHIP_ROLES = (ROLE_OWNER, ROLE_ADMINISTRATOR, ROLE_MEMBER)

# Membership lifecycle statuses
MEMBERSHIP_ACTIVE = "active"
MEMBERSHIP_SUSPENDED = "suspended"
MEMBERSHIP_INVITED = "invited"
MEMBERSHIP_STATUSES = (MEMBERSHIP_ACTIVE, MEMBERSHIP_SUSPENDED, MEMBERSHIP_INVITED)


class Institution(Base):
    """The root tenant entity representing a school, coaching institute, or college."""

    __tablename__ = "institutions"

    __table_args__ = (
        CheckConstraint(
            "institution_type IN ('school', 'coaching', 'college')",
            name="ck_institutions_type",
        ),
        CheckConstraint(
            "status IN ('active', 'suspended', 'archived')",
            name="ck_institutions_status",
        ),
        Index("ix_institutions_slug", "slug", unique=True),
        Index("ix_institutions_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    slug: Mapped[str] = mapped_column(
        String(100),
        unique=True,
        nullable=False,
    )

    institution_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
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

    # One-to-one settings configuration
    settings: Mapped["InstitutionSettings"] = relationship(
        "InstitutionSettings",
        back_populates="institution",
        uselist=False,
        cascade="all, delete-orphan",
    )

    # Scoped user memberships
    memberships: Mapped[list["InstitutionMembership"]] = relationship(
        "InstitutionMembership",
        back_populates="institution",
        cascade="all, delete-orphan",
    )


class InstitutionSettings(Base):
    """Configurable operational settings and display preferences for an institution."""

    __tablename__ = "institution_settings"

    __table_args__ = (
        CheckConstraint(
            "min_aggregation_size >= 1",
            name="ck_institution_settings_min_agg",
        ),
        Index("ix_institution_settings_institution_id", "institution_id", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    institution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("institutions.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )

    # Terminology configuration (e.g. {"level_name": "Grade", "group_name": "Section"})
    hierarchy_config: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    timezone: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="UTC",
    )

    language: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="en",
    )

    # Branding preferences (e.g. logo_url, brand colors)
    branding: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    # Optional feature flags
    features: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    # Minimum cohort size for aggregate student analytics (privacy safeguard)
    min_aggregation_size: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=5,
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

    institution: Mapped["Institution"] = relationship(
        "Institution",
        back_populates="settings",
    )


class InstitutionMembership(Base):
    """Associates a global User with an Institution with a scoped role and lifecycle status."""

    __tablename__ = "institution_memberships"

    __table_args__ = (
        UniqueConstraint(
            "institution_id",
            "user_id",
            name="uq_institution_memberships_user",
        ),
        CheckConstraint(
            "role IN ('owner', 'administrator', 'member')",
            name="ck_institution_memberships_role",
        ),
        CheckConstraint(
            "status IN ('active', 'suspended', 'invited')",
            name="ck_institution_memberships_status",
        ),
        Index("ix_institution_memberships_user_id", "user_id"),
        Index("ix_institution_memberships_institution_id", "institution_id"),
        Index("ix_institution_memberships_inst_user_status", "institution_id", "user_id", "status"),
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

    role: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=MEMBERSHIP_ACTIVE,
    )

    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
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

    institution: Mapped["Institution"] = relationship(
        "Institution",
        back_populates="memberships",
    )

    user: Mapped["User"] = relationship(
        "User",
    )
