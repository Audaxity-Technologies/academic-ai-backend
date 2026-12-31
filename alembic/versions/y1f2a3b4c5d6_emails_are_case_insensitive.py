"""Email addresses are unique regardless of letter case.

Revision ID: y1f2a3b4c5d6
Revises: x0e1f2a3b4c5
Create Date: 2026-12-31

An exact-match unique constraint let PROF@uni.edu register beside prof@uni.edu,
and invitations are matched in lower case, so the look-alike account could claim
an administrator invitation meant for someone else (2026-12 security audit).

Existing addresses are lowered first. If two accounts differ only in case the
migration stops and names neither: merging accounts is a decision for a person,
not for a migration, and it is safer to refuse than to pick one.
"""
import sqlalchemy as sa
from alembic import op

revision = "y1f2a3b4c5d6"
down_revision = "x0e1f2a3b4c5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    clashes = op.get_bind().execute(sa.text(
        "SELECT count(*) FROM (SELECT lower(email) FROM users "
        "GROUP BY lower(email) HAVING count(*) > 1) AS d")).scalar()
    if clashes:
        raise RuntimeError(
            f"{clashes} email address(es) belong to more than one account when "
            "letter case is ignored. Resolve them by hand, then run this again.")
    op.execute("UPDATE users SET email = lower(email) WHERE email <> lower(email)")
    op.create_index("uq_users_email_lower", "users", [sa.text("lower(email)")],
                    unique=True)


def downgrade() -> None:
    op.drop_index("uq_users_email_lower", table_name="users")
