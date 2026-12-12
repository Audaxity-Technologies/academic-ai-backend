"""Invitations to join a course, which the student accepts or declines

Additive. One new table; nothing existing is altered or removed, and current
enrolments are untouched — a person already in a course stays in it without an
invitation, because the invitation records consent given from now on rather than
claiming consent that was never asked for.

Revision ID: q3d4e5f6a7b8
Revises: p2c3d4e5f6a7
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "q3d4e5f6a7b8"
down_revision = "p2c3d4e5f6a7"
branch_labels = None
depends_on = None

TABLE = "course_invitations"
STATUSES = ("pending", "accepted", "declined", "revoked")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("course_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("invited_by_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False,
                  server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("responded_by_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    # Written into the migration as well as the model: a CHECK that lives only in
    # the ORM is invisible to the database, and this project has been bitten by
    # exactly that before (the membership-role defect).
    op.create_check_constraint(
        "ck_course_invitations_status", TABLE,
        "status IN " + str(STATUSES))
    op.create_index("ix_course_invitations_course_id", TABLE, ["course_id"])
    op.create_index("ix_course_invitations_email", TABLE, ["email"])
    # Partial: one *live* invitation per address per course. Answered ones are
    # kept as history, so a plain unique key would block ever inviting again.
    op.create_index(
        "uq_course_invitations_pending", TABLE, ["course_id", "email"],
        unique=True, postgresql_where=sa.text("status = 'pending'"))


def downgrade() -> None:
    op.drop_index("uq_course_invitations_pending", table_name=TABLE)
    op.drop_index("ix_course_invitations_email", table_name=TABLE)
    op.drop_index("ix_course_invitations_course_id", table_name=TABLE)
    op.drop_table(TABLE)
