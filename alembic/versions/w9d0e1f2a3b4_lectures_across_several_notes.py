"""A lecture written across several notes, to a length the student asked for

Adds one new table. Nothing existing is altered, so this migration touches no row
that is already there and is safe to run on a live database: the only effect is
that `course_lecture_scripts` begins to exist and starts empty.

The rows it will hold are derived content, like `note_lecture_scripts` beside it.
A student asking for half an hour on a module generates one, and deleting every
row costs a regeneration and nothing else — no student work lives here. That is
why `downgrade` simply drops the table.

Two constraints are written into the database rather than left to the model:
`scope` must be one of the three the service knows, and `target_minutes` must be
between 5 and 120. A lecture of 0 or 10,000 minutes is a bug on its way to a very
expensive generation, and the database is the last place to stop it.

Revision ID: w9d0e1f2a3b4
Revises: v8c9d0e1f2a3
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "w9d0e1f2a3b4"
down_revision = "v8c9d0e1f2a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "course_lecture_scripts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        # The note the student was reading when they asked. Deleting it takes the
        # lecture with it, which is right: the lecture is about that note's stretch
        # of the course and cannot be re-anchored anywhere else.
        sa.Column("note_id", UUID(as_uuid=True),
                  sa.ForeignKey("notes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("course_id", UUID(as_uuid=True),
                  sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False, server_default="module"),
        sa.Column("target_minutes", sa.Integer(), nullable=False,
                  server_default="30"),
        sa.Column("style", sa.String(20), nullable=False, server_default="detailed"),
        sa.Column("language", sa.String(12), nullable=False, server_default="en-IN"),
        # What it was built from, in teaching order. An entry's position here is the
        # `n{i}` its anchors carry, so this is also what tells the player which note
        # to scroll to.
        sa.Column("sources", JSONB(), nullable=False),
        sa.Column("opening", sa.Text(), nullable=False),
        sa.Column("closing", sa.Text()),
        sa.Column("chapters", JSONB(), nullable=False),
        sa.Column("beats", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("estimated_seconds", sa.Integer(), nullable=False,
                  server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        # Half an hour on a module and an hour on the same module are different
        # lectures, so the length is part of what makes a script unique.
        sa.UniqueConstraint("note_id", "scope", "target_minutes", "style", "language",
                            name="uq_course_lecture_scripts_request"),
        sa.CheckConstraint("scope IN ('this', 'module', 'all_previous')",
                           name="ck_course_lecture_scripts_scope"),
        sa.CheckConstraint("target_minutes BETWEEN 5 AND 120",
                           name="ck_course_lecture_scripts_minutes"),
    )
    op.create_index("ix_course_lecture_scripts_note",
                    "course_lecture_scripts", ["note_id"])
    op.create_index("ix_course_lecture_scripts_course",
                    "course_lecture_scripts", ["course_id"])


def downgrade() -> None:
    op.drop_index("ix_course_lecture_scripts_course",
                  table_name="course_lecture_scripts")
    op.drop_index("ix_course_lecture_scripts_note",
                  table_name="course_lecture_scripts")
    op.drop_table("course_lecture_scripts")
