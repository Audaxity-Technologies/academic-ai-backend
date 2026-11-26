"""Allow 'teaching_pdf' as a class material kind

One CHECK constraint replaced. No table is created, no column is added or dropped, no
row is read or rewritten, and no row count changes.

`class_materials.kind` is constrained in the database as well as in the model, which
is deliberate — this project learned once that a CHECK disagreeing with the ORM is
invisible to tests built from ORM metadata and fails only against real PostgreSQL. The
consequence is that adding a material kind is a migration, not just a tuple edit.

`teaching_pdf` is the detailed teacher-facing document: the lesson a teacher teaches
from, rendered to PDF, as distinct from `notes` (a short teaching aide) and `ppt` (what
the class sees projected).

Dropping and recreating a CHECK is safe in both directions here. Widening it on
upgrade cannot fail, because every existing row already holds one of the seven older
kinds. Narrowing it on downgrade would fail if any `teaching_pdf` row existed, so the
downgrade deletes those rows first: they are regenerable material with a file on disk,
not records of anything a person did, and a downgrade that cannot run is worse than
one that discards a regenerable artefact. The file left behind in
outputs/class_materials is harmless and is overwritten by the next generation.

Revision ID: n0a1b2c3d4e5
Revises: m9f0a1b62384
"""
import sqlalchemy as sa
from alembic import op

revision = "n0a1b2c3d4e5"
down_revision = "m9f0a1b62384"
branch_labels = None
depends_on = None

TABLE = "class_materials"
CONSTRAINT = "ck_class_material_kind"

OLD_KINDS = ("notes", "ppt", "examples", "practice", "activities", "recap",
             "assignment")
NEW_KINDS = ("teaching_pdf", *OLD_KINDS)


def _in(values: tuple[str, ...]) -> str:
    return "kind IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, _in(NEW_KINDS))


def downgrade() -> None:
    # Remove the rows the narrower constraint would reject, or it cannot be applied.
    op.execute(sa.text(f"DELETE FROM {TABLE} WHERE kind = 'teaching_pdf'"))
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, _in(OLD_KINDS))
