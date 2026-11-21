"""Let a lecture be delivered in a language other than the note's own

Additive to a table created in the previous revision and still empty of anything that
matters: `note_lecture_scripts` holds derived content, rebuilt by a model call whenever it
is missing.

One column and one widened unique key. A script is now identified by note, style **and**
language, so a Hindi explanation and an English one can both exist for the same note
without either replacing the other. The note itself is untouched: the student reads the
page as written while hearing it explained in another language, which is what a bilingual
classroom actually sounds like.

Existing rows are stamped `en-IN` — the accent the player already defaults to — so no row
becomes ambiguous and nothing has to be regenerated.

Revision ID: k7de9ca40168
Revises: j6cd8b93f057
"""
import sqlalchemy as sa
from alembic import op

revision = "k7de9ca40168"
down_revision = "j6cd8b93f057"
branch_labels = None
depends_on = None

CONSTRAINT = "uq_note_lecture_scripts_note_style"
TABLE = "note_lecture_scripts"


def upgrade() -> None:
    # Added with a default so existing rows are valid immediately, then the default is
    # dropped: the application always supplies the language, and a column default would
    # quietly hide a caller that forgot to.
    op.add_column(TABLE, sa.Column("language", sa.String(length=12), nullable=False,
                                   server_default="en-IN"))
    op.alter_column(TABLE, "language", server_default=None)

    # Widen the key rather than add a second one, so there is exactly one rule about
    # what makes a script unique.
    op.drop_constraint(CONSTRAINT, TABLE, type_="unique")
    op.create_unique_constraint(CONSTRAINT, TABLE, ["note_id", "style", "language"])


def downgrade() -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="unique")
    # Narrowing the key would fail if one note has scripts in two languages, which is
    # correct: those rows must be resolved deliberately before the old rule can return.
    op.create_unique_constraint(CONSTRAINT, TABLE, ["note_id", "style"])
    op.drop_column(TABLE, "language")
