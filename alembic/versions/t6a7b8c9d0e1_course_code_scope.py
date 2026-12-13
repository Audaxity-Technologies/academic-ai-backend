"""A course code is unique inside an institution, not across the platform

`ix_courses_code` was a globally unique index, so the second institution to
join could not create BCSE204L, CSE1001 or any other code a stranger already
held — and every Indian university uses the same AICTE-style codes.

This replaces it with two partial unique indexes:

* inside an institution, a code is that institution's;
* outside one, a code is the teacher's own.

Two partial indexes rather than one composite index on (institution_id, code),
because PostgreSQL treats NULLs as distinct: a composite index would let an
unlimited number of independent courses share a code, including one teacher's
own duplicates.

**This only loosens.** Every row that satisfied the old global constraint
satisfies both of these, so no existing course can be in violation and no data
moves.

Revision ID: t6a7b8c9d0e1
Revises: s5f6a7b8c9d0
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa

revision = "t6a7b8c9d0e1"
down_revision = "s5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_courses_code", table_name="courses")
    # Still indexed for lookup, just not unique.
    op.create_index("ix_courses_code", "courses", ["code"])
    op.create_index(
        "uq_courses_code_in_institution", "courses", ["institution_id", "code"],
        unique=True, postgresql_where=sa.text("institution_id IS NOT NULL"))
    op.create_index(
        "uq_courses_code_independent", "courses", ["teacher_id", "code"],
        unique=True, postgresql_where=sa.text("institution_id IS NULL"))


def downgrade() -> None:
    """Restoring the global index can fail, and that is the honest outcome.

    Once two institutions each hold BCSE204L, there is no global unique index
    to go back to. A downgrade on such a database raises rather than quietly
    deleting somebody's course.
    """
    op.drop_index("uq_courses_code_independent", table_name="courses")
    op.drop_index("uq_courses_code_in_institution", table_name="courses")
    op.drop_index("ix_courses_code", table_name="courses")
    op.create_index("ix_courses_code", "courses", ["code"], unique=True)
