"""Link courses to the institutional academic hierarchy

Additive. Two nullable columns on `courses`, with no default and no backfill, so every
existing course keeps working exactly as it does today as a standalone course belonging
to no institution. No row is read, rewritten or removed.

This is the whole bridge between the institutional hierarchy and the academic engine.
Before it, an institution could describe campuses, departments, years, terms and groups,
and none of that structure could reach a course, a lecture, a syllabus or a student's
mastery — the hierarchy was a set of administrative tables with nothing attached.

The smaller alternative was considered and rejected on evidence: there is no existing
column or association table joining `courses` to `institutions` or `academic_groups`, so
nothing could be reused. The larger alternative — `Subject`, `CourseOffering`,
`TeacherAssignment`, `StudentEnrollment` — was rejected because `courses.teacher_id` and
`course_students` already express teacher assignment and student enrolment, and a parallel
set of tables would duplicate the engine rather than connect to it.

`ON DELETE SET NULL` on both: removing an institution or archiving away a group must
never delete a course, its lectures, its notes or any student's mastery.

Revision ID: i5bf7a82e946
Revises: h4ae6f71d835
"""
import sqlalchemy as sa
from alembic import op

revision = "i5bf7a82e946"
down_revision = "h4ae6f71d835"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("courses", sa.Column("institution_id", sa.Uuid(), nullable=True))
    op.add_column("courses", sa.Column("academic_group_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_courses_institution", "courses", "institutions",
        ["institution_id"], ["id"], ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_courses_academic_group", "courses", "academic_groups",
        ["academic_group_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index("ix_courses_institution_id", "courses", ["institution_id"])
    op.create_index("ix_courses_academic_group_id", "courses", ["academic_group_id"])


def downgrade() -> None:
    op.drop_index("ix_courses_academic_group_id", table_name="courses")
    op.drop_index("ix_courses_institution_id", table_name="courses")
    op.drop_constraint("fk_courses_academic_group", "courses", type_="foreignkey")
    op.drop_constraint("fk_courses_institution", "courses", type_="foreignkey")
    op.drop_column("courses", "academic_group_id")
    op.drop_column("courses", "institution_id")
