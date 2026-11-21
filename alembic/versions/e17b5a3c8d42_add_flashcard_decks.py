"""Add flashcard decks

Additive. It creates one new table and makes one change to an existing table: a nullable
`deck_id` on `flashcards`, with no default and no backfill, so every existing card stays
exactly where it is — unfiled, with its schedule untouched. No row is read, rewritten or
removed, and every existing row count is unchanged by this revision.

A deck is organisation and nothing more. It holds no scheduling state: ease, repetitions,
interval and due date stay on the card, so moving a card between decks, or deleting a
deck, cannot alter when it next comes up.

Revision ID: e17b5a3c8d42
Revises: d93c6b4e07a1
"""
import sqlalchemy as sa
from alembic import op

revision = "e17b5a3c8d42"
down_revision = "d93c6b4e07a1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "flashcard_decks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        # One student cannot have two decks of the same name in one course. Two
        # students may both have a "Normalisation" deck.
        sa.UniqueConstraint("user_id", "course_id", "name",
                            name="uq_flashcard_decks_name"),
    )
    op.create_index("ix_flashcard_decks_user_id", "flashcard_decks", ["user_id"])
    op.create_index("ix_flashcard_decks_course_id", "flashcard_decks", ["course_id"])
    op.create_index("ix_flashcard_decks_owner_course", "flashcard_decks",
                    ["user_id", "course_id"])

    # The one change to an existing table: nullable, no default, no backfill. Deleting
    # a deck sets this back to NULL rather than removing the card.
    op.add_column("flashcards", sa.Column("deck_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_flashcards_deck", "flashcards", "flashcard_decks",
                          ["deck_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_flashcards_deck_id", "flashcards", ["deck_id"])


def downgrade() -> None:
    op.drop_index("ix_flashcards_deck_id", table_name="flashcards")
    op.drop_constraint("fk_flashcards_deck", "flashcards", type_="foreignkey")
    op.drop_column("flashcards", "deck_id")
    for name in ("ix_flashcard_decks_owner_course", "ix_flashcard_decks_course_id",
                 "ix_flashcard_decks_user_id"):
        op.drop_index(name, table_name="flashcard_decks")
    op.drop_table("flashcard_decks")
