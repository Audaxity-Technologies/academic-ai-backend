"""Invitations to join an institution, which the person accepts

Additive: one new table. Existing memberships are untouched — this is how new
ones get made from now on, not a rewrite of the ones that exist.

Revision ID: u7b8c9d0e1f2
Revises: t6a7b8c9d0e1
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "u7b8c9d0e1f2"
down_revision = "t6a7b8c9d0e1"
branch_labels = None
depends_on = None

TABLE = "institution_invitations"
STATUSES = ("pending", "accepted", "declined", "revoked")
ROLES = ("member", "administrator")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("institution_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("institutions.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False,
                  server_default="member"),
        sa.Column("status", sa.String(length=16), nullable=False,
                  server_default="pending"),
        sa.Column("invited_by_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("responded_by_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    # In the migration as well as the model: a CHECK that lives only in the ORM
    # is invisible to the database.
    op.create_check_constraint("ck_institution_invitations_status", TABLE,
                               "status IN " + str(STATUSES))
    op.create_check_constraint("ck_institution_invitations_role", TABLE,
                               "role IN " + str(ROLES))
    op.create_index("ix_institution_invitations_institution", TABLE,
                    ["institution_id"])
    op.create_index("ix_institution_invitations_email", TABLE, ["email"])
    op.create_index("uq_institution_invitations_pending", TABLE,
                    ["institution_id", "email"], unique=True,
                    postgresql_where=sa.text("status = 'pending'"))


def downgrade() -> None:
    op.drop_index("uq_institution_invitations_pending", table_name=TABLE)
    op.drop_index("ix_institution_invitations_email", table_name=TABLE)
    op.drop_index("ix_institution_invitations_institution", table_name=TABLE)
    op.drop_table(TABLE)
