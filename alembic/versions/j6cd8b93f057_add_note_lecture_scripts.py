"""Add stored lecture scripts for notes

Additive. One new table, no change to any existing table, no row read, rewritten or
removed.

A lecture script is derived content: it is written from a note by a model call, and the
note is the source of truth. Dropping this table costs nothing but the regeneration, and
no student work lives in it — which is why it is keyed to the note and cascades with it.

`note_revision` stores the note's `updated_at` at the time of writing. A note edited
afterwards makes its script stale, which the player reports rather than narrating prose
that has since changed.

Revision ID: j6cd8b93f057
Revises: i5bf7a82e946
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "j6cd8b93f057"
down_revision = "i5bf7a82e946"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "note_lecture_scripts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("note_id", sa.Uuid(), nullable=False),
        sa.Column("style", sa.String(length=20), nullable=False),
        sa.Column("note_revision", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opening", sa.Text(), nullable=False),
        sa.Column("closing", sa.Text(), nullable=True),
        sa.Column("chapters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("beats", sa.Integer(), nullable=False),
        sa.Column("estimated_seconds", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["note_id"], ["notes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        # One script per note per explanation style, so two students with different
        # preferences each get their own without a second table.
        sa.UniqueConstraint("note_id", "style",
                            name="uq_note_lecture_scripts_note_style"),
    )
    op.create_index("ix_note_lecture_scripts_note", "note_lecture_scripts",
                    ["note_id"])


def downgrade() -> None:
    op.drop_index("ix_note_lecture_scripts_note", table_name="note_lecture_scripts")
    op.drop_table("note_lecture_scripts")
