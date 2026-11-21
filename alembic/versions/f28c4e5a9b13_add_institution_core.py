"""Add institution core, settings, and memberships

Additive. It creates three new tables:
- `institutions`: the root tenant boundary for schools, coaching institutes, and colleges.
- `institution_settings`: configurable hierarchy labels, timezone, language, and privacy thresholds.
- `institution_memberships`: multi-institution scoped user roles and lifecycle statuses.

Makes zero changes to existing tables or user authentication rows.
Fully reversible.

Revision ID: f28c4e5a9b13
Revises: e17b5a3c8d42
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f28c4e5a9b13"
down_revision = "e17b5a3c8d42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Institutions
    op.create_table(
        "institutions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("institution_type", sa.String(length=50), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug", name="uq_institutions_slug"),
        sa.CheckConstraint(
            "institution_type IN ('school', 'coaching', 'college')",
            name="ck_institutions_type",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'archived')",
            name="ck_institutions_status",
        ),
    )
    op.create_index("ix_institutions_slug", "institutions", ["slug"], unique=True)
    op.create_index("ix_institutions_status", "institutions", ["status"])

    # 2. Institution Settings
    op.create_table(
        "institution_settings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("institution_id", sa.Uuid(), nullable=False),
        sa.Column("hierarchy_config", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("timezone", sa.String(length=50), server_default="UTC", nullable=False),
        sa.Column("language", sa.String(length=20), server_default="en", nullable=False),
        sa.Column("branding", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("features", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("min_aggregation_size", sa.Integer(), server_default="5", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("institution_id", name="uq_institution_settings_institution"),
        sa.CheckConstraint("min_aggregation_size >= 1", name="ck_institution_settings_min_agg"),
    )
    op.create_index(
        "ix_institution_settings_institution_id",
        "institution_settings",
        ["institution_id"],
        unique=True,
    )

    # 3. Institution Memberships
    op.create_table(
        "institution_memberships",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("institution_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column(
            "joined_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("institution_id", "user_id", name="uq_institution_memberships_user"),
        sa.CheckConstraint(
            "role IN ('owner', 'administrator')",
            name="ck_institution_memberships_role",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'invited')",
            name="ck_institution_memberships_status",
        ),
    )
    op.create_index(
        "ix_institution_memberships_institution_id",
        "institution_memberships",
        ["institution_id"],
    )
    op.create_index(
        "ix_institution_memberships_user_id",
        "institution_memberships",
        ["user_id"],
    )
    op.create_index(
        "ix_institution_memberships_inst_user_status",
        "institution_memberships",
        ["institution_id", "user_id", "status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_institution_memberships_inst_user_status",
        table_name="institution_memberships",
    )
    op.drop_index("ix_institution_memberships_user_id", table_name="institution_memberships")
    op.drop_index(
        "ix_institution_memberships_institution_id",
        table_name="institution_memberships",
    )
    op.drop_table("institution_memberships")

    op.drop_index(
        "ix_institution_settings_institution_id",
        table_name="institution_settings",
    )
    op.drop_table("institution_settings")

    op.drop_index("ix_institutions_status", table_name="institutions")
    op.drop_index("ix_institutions_slug", table_name="institutions")
    op.drop_table("institutions")
