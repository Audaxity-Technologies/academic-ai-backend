"""Lecture context for AI tutor conversations

Two nullable columns added; nothing dropped, no row rewritten.

- `conversation_threads.lecture_id`: the lecture a student was studying when they
  started the conversation. NULL means the whole course (every existing thread).
  ON DELETE SET NULL, so removing a lecture keeps the student's conversation.
- `conversation_messages.details`: per-message metadata the tutor needs to show a
  turn again — how the question was asked (typed or spoken), the passage the
  student selected, whether the answer was found in the notes, a separately
  labelled general explanation, and suggested follow-ups. No audio is stored.

Revision ID: o1b2c3d4e5f6
Revises: n0a1b2c3d4e5
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "o1b2c3d4e5f6"
down_revision = "n0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_threads",
        sa.Column("lecture_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("lectures.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_conversation_threads_lecture_id", "conversation_threads",
                    ["lecture_id"])
    op.add_column("conversation_messages",
                  sa.Column("details", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("conversation_messages", "details")
    op.drop_index("ix_conversation_threads_lecture_id", table_name="conversation_threads")
    op.drop_column("conversation_threads", "lecture_id")
