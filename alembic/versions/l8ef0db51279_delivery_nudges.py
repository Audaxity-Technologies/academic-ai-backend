"""Record delivery concerns raised with teaching staff

One new table and nothing else. No existing table is altered, no column is dropped, no
data is rewritten, and no row count changes — the table is created empty.

`delivery_nudges` holds one row per concern raised about one course, by one person, on
one day: who it was for, who raised it, which finding prompted it, what the dashboard
said at the time, and anything the sender added. The finding is stored as text on
purpose, so the record still makes sense after the problem is fixed and the numbers move.

A staff nudge is deliberately not a `student_notifications` row. That table's delivery is
filtered by student notification preferences, its `kind` is constrained by a CHECK to six
student event types, and a notification is a dismissible event rather than an auditable
note from one colleague to another. Widening that CHECK to carry staff messages would mix
two different things in one table and make the student notification preferences
meaningless for half its rows.

Revision ID: l8ef0db51279
Revises: k7de9ca40168
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "l8ef0db51279"
down_revision = "k7de9ca40168"
branch_labels = None
depends_on = None

TABLE = "delivery_nudges"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("institution_id", UUID(as_uuid=True),
                  sa.ForeignKey("institutions.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("course_id", UUID(as_uuid=True),
                  sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("teacher_id", UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("raised_by", UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("finding", sa.Text()),
        sa.Column("message", sa.Text()),
        sa.Column("raised_on", sa.Date(), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        # One nudge per course, per reason, per person, per day. This exists to stop
        # the same concern being sent twice by accident — a double-clicked button or a
        # resubmitted form — not to stop someone chasing the same problem again next
        # week, which is legitimate and is recorded as a separate row.
        sa.UniqueConstraint("course_id", "reason", "raised_by", "raised_on",
                            name="uq_delivery_nudges_daily"),
        # Constrained in the database as well as the model. The lesson from the
        # membership-role defect earlier in this project: a CHECK that disagrees with
        # the ORM is invisible to tests built from ORM metadata and fails only against
        # real PostgreSQL.
        sa.CheckConstraint(
            "reason IN ('unpublished_backlog', 'silent', 'behind_syllabus', "
            "'no_syllabus', 'no_lectures', 'other')",
            name="ck_delivery_nudges_reason",
        ),
    )
    op.create_index("ix_delivery_nudges_course", TABLE, ["course_id"])
    # The two reads this table serves: a teacher's own list, and an institution's
    # recent history. Both are newest-first.
    op.create_index("ix_delivery_nudges_teacher", TABLE, ["teacher_id", "created_at"])
    op.create_index("ix_delivery_nudges_institution", TABLE,
                    ["institution_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_delivery_nudges_institution", table_name=TABLE)
    op.drop_index("ix_delivery_nudges_teacher", table_name=TABLE)
    op.drop_index("ix_delivery_nudges_course", table_name=TABLE)
    op.drop_table(TABLE)
