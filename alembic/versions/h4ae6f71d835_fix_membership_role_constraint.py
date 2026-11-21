"""Allow the 'member' institution membership role in the database

Additive and corrective. `f28c4e5a9b13` created `institution_memberships` with

    CHECK (role IN ('owner', 'administrator'))

Phase 2 then introduced `ROLE_MEMBER = "member"` on the ORM model and in its
`CheckConstraint`, which is what every scoped role assignment hangs off: a campus
administrator or department head is a `member` whose access comes from an
`InstitutionRoleAssignment`. Changing a SQLAlchemy model does not change a database that
has already been migrated, so against PostgreSQL every attempt to create a member
membership would have been rejected with a CheckViolation.

The existing test suite could not catch this. It builds SQLite tables from the ORM
metadata, so it exercised the model's constraint rather than the one the migration
actually deployed.

This revision replaces the constraint. It reads no row, rewrites no row and removes
nothing: the new constraint is strictly wider than the old one, so every row that
satisfied the old one still satisfies this one, and the table is not rebuilt.

Revision ID: h4ae6f71d835
Revises: g39d5e6b0c24
"""
from alembic import op

revision = "h4ae6f71d835"
down_revision = "g39d5e6b0c24"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_institution_memberships_role"
TABLE = "institution_memberships"


def upgrade() -> None:
    # Widening a CHECK means dropping and recreating it; PostgreSQL validates the new
    # one against existing rows, and every 'owner' or 'administrator' row passes.
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(
        CONSTRAINT, TABLE,
        "role IN ('owner', 'administrator', 'member')",
    )


def downgrade() -> None:
    # Narrowing again would fail against any 'member' row, which is correct: those rows
    # would have to be resolved deliberately before the old constraint could return.
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(
        CONSTRAINT, TABLE,
        "role IN ('owner', 'administrator')",
    )
