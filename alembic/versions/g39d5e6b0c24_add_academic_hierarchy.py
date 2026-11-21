"""Add campuses, departments, academic years, terms, groups, and role assignments

Additive. Creates six new tables:
- `campuses`: physical and operational branches.
- `departments`: academic divisions.
- `academic_years`: calendar cycle with single current-year guarantee.
- `academic_terms`: semesters, trimesters, cycles within an academic year.
- `academic_groups`: polymorphic cohorts (grades, sections, batches) with hierarchical self-reference.
- `institution_role_assignments`: granular, scoped permissions for campus admins, department heads, and coordinators.

Revision ID: g39d5e6b0c24
Revises: f28c4e5a9b13
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "g39d5e6b0c24"
down_revision = "f28c4e5a9b13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Campuses
    op.create_table(
        "campuses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("institution_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("timezone", sa.String(length=50), nullable=True),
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
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("institution_id", "name", name="uq_campuses_inst_name"),
        sa.CheckConstraint(
            "status IN ('active', 'inactive', 'archived')",
            name="ck_campuses_status",
        ),
    )
    op.create_index("ix_campuses_institution_id", "campuses", ["institution_id"])
    op.create_index("ix_campuses_inst_status", "campuses", ["institution_id", "status"])

    # 2. Departments
    op.create_table(
        "departments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("institution_id", sa.Uuid(), nullable=False),
        sa.Column("campus_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=True),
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
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["campus_id"], ["campuses.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('active', 'inactive', 'archived')",
            name="ck_departments_status",
        ),
    )
    op.create_index("ix_departments_institution_id", "departments", ["institution_id"])
    op.create_index("ix_departments_campus_id", "departments", ["campus_id"])
    op.create_index("ix_departments_inst_status", "departments", ["institution_id", "status"])

    # 3. Academic Years
    op.create_table(
        "academic_years",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("institution_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="planned", nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("false"), nullable=False),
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
        sa.UniqueConstraint("institution_id", "name", name="uq_academic_years_inst_name"),
        sa.CheckConstraint("start_date < end_date", name="ck_academic_years_dates"),
        sa.CheckConstraint(
            "status IN ('planned', 'active', 'completed', 'archived')",
            name="ck_academic_years_status",
        ),
    )
    op.create_index("ix_academic_years_institution_id", "academic_years", ["institution_id"])
    op.create_index("ix_academic_years_inst_status", "academic_years", ["institution_id", "status"])
    op.create_index(
        "uq_academic_years_current",
        "academic_years",
        ["institution_id"],
        unique=True,
        postgresql_where=sa.text("is_current = true"),
    )

    # 4. Academic Terms
    op.create_table(
        "academic_terms",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("institution_id", sa.Uuid(), nullable=False),
        sa.Column("academic_year_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=True),
        sa.Column("term_type", sa.String(length=50), server_default="semester", nullable=False),
        sa.Column("sequence_number", sa.Integer(), server_default="1", nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="planned", nullable=False),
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
        sa.ForeignKeyConstraint(["academic_year_id"], ["academic_years.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("academic_year_id", "name", name="uq_academic_terms_year_name"),
        sa.UniqueConstraint("academic_year_id", "sequence_number", name="uq_academic_terms_year_seq"),
        sa.CheckConstraint("start_date < end_date", name="ck_academic_terms_dates"),
        sa.CheckConstraint("sequence_number >= 1", name="ck_academic_terms_seq"),
        sa.CheckConstraint(
            "status IN ('planned', 'active', 'completed', 'archived')",
            name="ck_academic_terms_status",
        ),
        sa.CheckConstraint(
            "term_type IN ('semester', 'trimester', 'quarter', 'cycle', 'custom')",
            name="ck_academic_terms_type",
        ),
    )
    op.create_index("ix_academic_terms_institution_id", "academic_terms", ["institution_id"])
    op.create_index("ix_academic_terms_academic_year_id", "academic_terms", ["academic_year_id"])

    # 5. Academic Groups
    op.create_table(
        "academic_groups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("institution_id", sa.Uuid(), nullable=False),
        sa.Column("campus_id", sa.Uuid(), nullable=True),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("academic_year_id", sa.Uuid(), nullable=True),
        sa.Column("academic_term_id", sa.Uuid(), nullable=True),
        sa.Column("parent_group_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=True),
        sa.Column("group_type", sa.String(length=50), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("capacity", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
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
        sa.ForeignKeyConstraint(["campus_id"], ["campuses.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["department_id"], ["departments.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["academic_year_id"], ["academic_years.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["academic_term_id"], ["academic_terms.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["parent_group_id"], ["academic_groups.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('active', 'inactive', 'archived')",
            name="ck_academic_groups_status",
        ),
        sa.CheckConstraint(
            "capacity IS NULL OR capacity >= 1",
            name="ck_academic_groups_capacity",
        ),
    )
    op.create_index("ix_academic_groups_institution_id", "academic_groups", ["institution_id"])
    op.create_index("ix_academic_groups_parent_id", "academic_groups", ["parent_group_id"])
    op.create_index("ix_academic_groups_campus_id", "academic_groups", ["campus_id"])
    op.create_index("ix_academic_groups_dept_id", "academic_groups", ["department_id"])
    op.create_index("ix_academic_groups_year_id", "academic_groups", ["academic_year_id"])
    op.create_index("ix_academic_groups_term_id", "academic_groups", ["academic_term_id"])
    op.create_index("ix_academic_groups_type", "academic_groups", ["institution_id", "group_type"])

    # 6. Scoped Role Assignments
    op.create_table(
        "institution_role_assignments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("institution_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=50), nullable=False),
        sa.Column("scope_type", sa.String(length=20), nullable=False),
        sa.Column("campus_id", sa.Uuid(), nullable=True),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("academic_group_id", sa.Uuid(), nullable=True),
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
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["membership_id"], ["institution_memberships.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["campus_id"], ["campuses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["department_id"], ["departments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["academic_group_id"], ["academic_groups.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "role IN ('academic_director', 'campus_admin', 'department_head', 'academic_coordinator')",
            name="ck_role_assignments_role",
        ),
        sa.CheckConstraint(
            "scope_type IN ('institution', 'campus', 'department', 'group')",
            name="ck_role_assignments_scope_type",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'revoked')",
            name="ck_role_assignments_status",
        ),
    )
    op.create_index("ix_role_assignments_inst_user", "institution_role_assignments", ["institution_id", "user_id"])
    op.create_index("ix_role_assignments_membership", "institution_role_assignments", ["membership_id"])
    op.create_index("ix_role_assignments_campus", "institution_role_assignments", ["campus_id"])
    op.create_index("ix_role_assignments_dept", "institution_role_assignments", ["department_id"])
    op.create_index("ix_role_assignments_group", "institution_role_assignments", ["academic_group_id"])


def downgrade() -> None:
    op.drop_index("ix_role_assignments_group", table_name="institution_role_assignments")
    op.drop_index("ix_role_assignments_dept", table_name="institution_role_assignments")
    op.drop_index("ix_role_assignments_campus", table_name="institution_role_assignments")
    op.drop_index("ix_role_assignments_membership", table_name="institution_role_assignments")
    op.drop_index("ix_role_assignments_inst_user", table_name="institution_role_assignments")
    op.drop_table("institution_role_assignments")

    op.drop_index("ix_academic_groups_type", table_name="academic_groups")
    op.drop_index("ix_academic_groups_term_id", table_name="academic_groups")
    op.drop_index("ix_academic_groups_year_id", table_name="academic_groups")
    op.drop_index("ix_academic_groups_dept_id", table_name="academic_groups")
    op.drop_index("ix_academic_groups_campus_id", table_name="academic_groups")
    op.drop_index("ix_academic_groups_parent_id", table_name="academic_groups")
    op.drop_index("ix_academic_groups_institution_id", table_name="academic_groups")
    op.drop_table("academic_groups")

    op.drop_index("ix_academic_terms_academic_year_id", table_name="academic_terms")
    op.drop_index("ix_academic_terms_institution_id", table_name="academic_terms")
    op.drop_table("academic_terms")

    op.drop_index("uq_academic_years_current", table_name="academic_years")
    op.drop_index("ix_academic_years_inst_status", table_name="academic_years")
    op.drop_index("ix_academic_years_institution_id", table_name="academic_years")
    op.drop_table("academic_years")

    op.drop_index("ix_departments_inst_status", table_name="departments")
    op.drop_index("ix_departments_campus_id", table_name="departments")
    op.drop_index("ix_departments_institution_id", table_name="departments")
    op.drop_table("departments")

    op.drop_index("ix_campuses_inst_status", table_name="campuses")
    op.drop_index("ix_campuses_institution_id", table_name="campuses")
    op.drop_table("campuses")
