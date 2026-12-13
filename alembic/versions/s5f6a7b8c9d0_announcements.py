"""What the class was told, waiting on the teacher or already told

Additive: one new table, nothing existing altered.

Revision ID: s5f6a7b8c9d0
Revises: r4e5f6a7b8c9
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "s5f6a7b8c9d0"
down_revision = "r4e5f6a7b8c9"
branch_labels = None
depends_on = None

TABLE = "announcements"
SOURCES = ("spoken", "teacher")
STATUSES = ("pending", "published", "dismissed")
KINDS = ("test", "bring", "deadline", "schedule", "other")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("course_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("lecture_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("lectures.id", ondelete="CASCADE"), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False,
                  server_default="other"),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("heard", sa.Text(), nullable=True),
        sa.Column("happens_on", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False,
                  server_default="pending"),
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("approved_by_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
    )
    # In the migration as well as the model: a CHECK that lives only in the ORM
    # is invisible to the database, which this project has been bitten by.
    op.create_check_constraint("ck_announcements_source", TABLE,
                               "source IN " + str(SOURCES))
    op.create_check_constraint("ck_announcements_status", TABLE,
                               "status IN " + str(STATUSES))
    op.create_check_constraint("ck_announcements_kind", TABLE,
                               "kind IN " + str(KINDS))
    op.create_index("ix_announcements_course_id", TABLE, ["course_id"])
    op.create_index("ix_announcements_lecture_id", TABLE, ["lecture_id"])


def downgrade() -> None:
    op.drop_index("ix_announcements_lecture_id", table_name=TABLE)
    op.drop_index("ix_announcements_course_id", table_name=TABLE)
    op.drop_table(TABLE)
