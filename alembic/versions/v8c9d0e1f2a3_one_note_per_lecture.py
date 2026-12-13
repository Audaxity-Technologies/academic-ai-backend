"""One note per lecture, enforced by the database

The model has declared `lecture_id` unique since the table was written, but the
migration that created `notes` only made a plain index, so the constraint existed
in Python and not in PostgreSQL. The database is the one that counts: `save_note`
inserted a second row for a lecture whose notes were made again, and
`get_by_lecture` had no ordering, so which note a teacher saw was decided by the
query planner.

`save_note` now replaces the existing note, and this makes the rule the model
always claimed true where it is actually enforced.

Checked before writing this: the table holds 26 notes and no lecture has more than
one, so the constraint applies without touching any row. If a deployment does have
duplicates, this migration fails loudly rather than deleting a teacher's notes to
make itself pass — resolve them by hand first, with the query in the comment below.

Revision ID: v8c9d0e1f2a3
Revises: u7b8c9d0e1f2
"""
from alembic import op

revision = "v8c9d0e1f2a3"
down_revision = "u7b8c9d0e1f2"
branch_labels = None
depends_on = None

# Duplicates, should this ever fail:
#   select lecture_id, count(*), array_agg(id order by created_at)
#   from notes group by lecture_id having count(*) > 1;


def upgrade() -> None:
    # The unique index replaces the plain one rather than sitting beside it: two
    # indexes on one column is one index too many to maintain on every write.
    op.drop_index("ix_notes_lecture_id", table_name="notes")
    op.create_index("ix_notes_lecture_id", "notes", ["lecture_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_notes_lecture_id", table_name="notes")
    op.create_index("ix_notes_lecture_id", "notes", ["lecture_id"], unique=False)
