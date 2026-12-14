"""A student can mark a passage of a note and keep their own words about it

Adds one table. Nothing existing is altered, so this touches no row that is already
there and is safe on a live database.

Unlike `student_bookmarks` beside it, this table holds a copy of a fragment of a
note, because the thing a student marked *is* text and coordinates alone would show
nothing once the note changed. That copy belongs to one student: `user_id` is the
first column every read filters on, and there is no route anywhere that lists
another student's highlights.

Three constraints are written into the database rather than left to the model: the
kind must be one the service knows, the range must actually describe a passage
(`end > start`), and the quote must be between 1 and 2000 characters. A highlight of
zero length or of a whole note is a bug in a client, and the database is the last
place to stop it.

Revision ID: x0e1f2a3b4c5
Revises: w9d0e1f2a3b4
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "x0e1f2a3b4c5"
down_revision = "w9d0e1f2a3b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "note_highlights",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        # The student whose reading this is. Deleting them takes their highlights.
        sa.Column("user_id", UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("note_id", UUID(as_uuid=True),
                  sa.ForeignKey("notes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("course_id", UUID(as_uuid=True),
                  sa.ForeignKey("courses.id", ondelete="CASCADE")),
        # Which element of the note, in the scheme anchor_targets defines.
        sa.Column("anchor", sa.String(80), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        # The words as they stood when marked, so a later edit is detectable
        # rather than silently moving the highlight to different words.
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False,
                  server_default="important"),
        sa.Column("note", sa.Text()),
        sa.Column("note_revision", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('important', 'unsure', 'exam')",
                           name="ck_note_highlights_kind"),
        sa.CheckConstraint("start_offset >= 0 AND end_offset > start_offset",
                           name="ck_note_highlights_range"),
        sa.CheckConstraint("char_length(quote) BETWEEN 1 AND 2000",
                           name="ck_note_highlights_quote"),
    )
    # Every read is "this student, this note".
    op.create_index("ix_note_highlights_owner_note", "note_highlights",
                    ["user_id", "note_id"])
    op.create_index("ix_note_highlights_note", "note_highlights", ["note_id"])
    op.create_index("ix_note_highlights_user_id", "note_highlights", ["user_id"])
    op.create_index("ix_note_highlights_course_id", "note_highlights", ["course_id"])


def downgrade() -> None:
    op.drop_index("ix_note_highlights_course_id", table_name="note_highlights")
    op.drop_index("ix_note_highlights_user_id", table_name="note_highlights")
    op.drop_index("ix_note_highlights_note", table_name="note_highlights")
    op.drop_index("ix_note_highlights_owner_note", table_name="note_highlights")
    op.drop_table("note_highlights")
