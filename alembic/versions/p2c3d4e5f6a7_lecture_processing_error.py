"""Why a lecture's processing failed

One nullable column added; nothing dropped, no row rewritten.

- `lectures.processing_error`: a sentence for the teacher when turning a submitted
  lecture into notes failed (an AI outage, an unreadable recording, a restart
  mid-run). Processing now runs in the background, so the reason can no longer
  travel back in the submitting request's error response. NULL for every
  existing lecture.

Revision ID: p2c3d4e5f6a7
Revises: o1b2c3d4e5f6
"""
import sqlalchemy as sa
from alembic import op

revision = "p2c3d4e5f6a7"
down_revision = "o1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("lectures",
                  sa.Column("processing_error", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("lectures", "processing_error")
