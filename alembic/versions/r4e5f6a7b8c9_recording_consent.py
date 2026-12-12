"""Who was told a class is recorded, and what they said

Additive: two new tables, nothing existing altered. Courses that were already
being recorded keep their lectures; what changes is that the next recording asks
the teacher to confirm the class has been told.

Revision ID: r4e5f6a7b8c9
Revises: q3d4e5f6a7b8
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "r4e5f6a7b8c9"
down_revision = "q3d4e5f6a7b8"
branch_labels = None
depends_on = None

NOTICES = "course_recording_notices"
CONSENTS = "recording_consents"
DECISIONS = ("granted", "declined", "withdrawn")


def upgrade() -> None:
    op.create_table(
        NOTICES,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("course_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("courses.id", ondelete="CASCADE"),
                  nullable=False, unique=True),
        sa.Column("acknowledged_by_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("notice_text", sa.Text(), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        CONSENTS,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("course_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("is_minor", sa.Boolean(), nullable=False,
                  server_default=sa.false()),
        sa.Column("guardian_email", sa.String(length=320), nullable=True),
        sa.Column("guardian_confirmed_at", sa.DateTime(timezone=True),
                  nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_recording_consents_decision", CONSENTS,
        "decision IN " + str(DECISIONS))
    # A minor's row is not consent until a guardian is named.
    op.create_check_constraint(
        "ck_recording_consents_guardian_for_minor", CONSENTS,
        "is_minor = false OR guardian_email IS NOT NULL")
    op.create_index("uq_recording_consents_person_course", CONSENTS,
                    ["course_id", "user_id"], unique=True)
    op.create_index("ix_recording_consents_course_id", CONSENTS, ["course_id"])


def downgrade() -> None:
    op.drop_index("ix_recording_consents_course_id", table_name=CONSENTS)
    op.drop_index("uq_recording_consents_person_course", table_name=CONSENTS)
    op.drop_table(CONSENTS)
    op.drop_table(NOTICES)
