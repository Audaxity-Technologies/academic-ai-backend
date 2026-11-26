"""Teaching planner: course delivery settings, class-by-class plans, class materials

Purely additive. Four new tables, created empty, plus nullable columns on four
existing tables. No column is dropped, no type is changed, no row is rewritten, and
no row count changes. A course that existed before this migration keeps working
exactly as it did: every new column is nullable, and code treats "no plan" as the
normal state rather than an error.

Why the new columns sit on existing tables instead of a side table:

`courses` gains the delivery settings (semester, department, term dates, cadence,
class length). They describe the course itself, and the planner is not the only thing
that wants them — a dashboard listing "Semester 3, Computer Science" should not have
to join through a plan that may not exist.

`syllabus_units` and `syllabus_topics` gain `official_hours`, the hours the syllabus
document itself prints. It belongs with the extracted structure, not with the plan,
because it is a fact about the document and survives any number of replanning runs.
Null means the document did not state hours; it does not mean zero.

`lectures` gains `planned_class_id` so a recorded lecture can say which planned class
it was delivered for. ON DELETE SET NULL on purpose: deleting a plan must never
delete the teaching it produced, and a lecture recorded outside any plan is valid.

The CHECK constraints are written in the database as well as in the models. The
lesson from the earlier membership-role defect in this project is that a CHECK which
disagrees with the ORM is invisible to tests built from ORM metadata and only fails
against real PostgreSQL, so both are declared from the same tuples.

Revision ID: m9f0a1b62384
Revises: l8ef0db51279
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "m9f0a1b62384"
down_revision = "l8ef0db51279"
branch_labels = None
depends_on = None

PLANS = "teaching_plans"
CLASSES = "planned_classes"
CLASS_TOPICS = "planned_class_topics"
MATERIALS = "class_materials"

MATERIAL_KINDS = ("notes", "ppt", "examples", "practice", "activities", "recap",
                  "assignment")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    op.create_table(
        PLANS,
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("course_id", UUID(as_uuid=True),
                  sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("syllabus_document_id", UUID(as_uuid=True),
                  sa.ForeignKey("syllabus_documents.id", ondelete="SET NULL")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(length=20), nullable=False,
                  server_default="draft"),
        sa.Column("source", sa.String(length=20), nullable=False, server_default="ai"),
        sa.Column("assumptions", JSONB()),
        sa.Column("basis", JSONB()),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("approved_by", UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("course_id", "version",
                            name="uq_teaching_plan_course_version"),
        sa.CheckConstraint(_in("status", ("draft", "approved", "superseded")),
                           name="ck_teaching_plan_status"),
        sa.CheckConstraint(_in("source", ("ai", "deterministic", "teacher")),
                           name="ck_teaching_plan_source"),
        # An approved plan must record when it was approved. Approval is the moment a
        # proposal becomes the schedule a teacher is accountable to, so it is not
        # allowed to be anonymous in time.
        sa.CheckConstraint("status <> 'approved' OR approved_at IS NOT NULL",
                           name="ck_teaching_plan_approved_at"),
    )
    op.create_index("ix_teaching_plans_course_id", PLANS, ["course_id"])
    # One approved plan per course, enforced in the database rather than by a service
    # check that two concurrent approvals could both pass.
    # Declared for SQLite too, so a non-PostgreSQL target gets the same partial index
    # rather than a plain unique one that would permit only a single plan per course.
    op.create_index("uq_teaching_plan_approved_course", PLANS, ["course_id"],
                    unique=True, postgresql_where=sa.text("status = 'approved'"),
                    sqlite_where=sa.text("status = 'approved'"))

    op.create_table(
        CLASSES,
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("teaching_plan_id", UUID(as_uuid=True),
                  sa.ForeignKey(f"{PLANS}.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False,
                  server_default="lecture"),
        sa.Column("status", sa.String(length=20), nullable=False,
                  server_default="planned"),
        sa.Column("scheduled_on", sa.Date()),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("objectives", JSONB()),
        sa.Column("teaching_notes", sa.Text()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("teaching_plan_id", "sequence",
                            name="uq_planned_class_sequence"),
        sa.CheckConstraint(
            _in("kind", ("lecture", "revision", "assessment", "buffer")),
            name="ck_planned_class_kind"),
        sa.CheckConstraint(_in("status", ("planned", "completed", "cancelled")),
                           name="ck_planned_class_status"),
        sa.CheckConstraint("duration_minutes BETWEEN 10 AND 600",
                           name="ck_planned_class_duration"),
    )
    op.create_index("ix_planned_classes_plan_id", CLASSES, ["teaching_plan_id"])

    op.create_table(
        CLASS_TOPICS,
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("planned_class_id", UUID(as_uuid=True),
                  sa.ForeignKey(f"{CLASSES}.id", ondelete="CASCADE"), nullable=False),
        sa.Column("syllabus_topic_id", UUID(as_uuid=True),
                  sa.ForeignKey("syllabus_topics.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("allocated_minutes", sa.Integer()),
        sa.Column("source", sa.String(length=20), nullable=False, server_default="ai"),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        # A topic appears at most once in a given class. Teaching the same topic again
        # in a later class is legitimate and is a row against that other class.
        sa.UniqueConstraint("planned_class_id", "syllabus_topic_id",
                            name="uq_planned_class_topic"),
        sa.CheckConstraint(_in("source", ("ai", "deterministic", "teacher")),
                           name="ck_planned_class_topic_source"),
    )
    op.create_index("ix_planned_class_topics_class_id", CLASS_TOPICS,
                    ["planned_class_id"])
    op.create_index("ix_planned_class_topics_topic_id", CLASS_TOPICS,
                    ["syllabus_topic_id"])

    op.create_table(
        MATERIALS,
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("planned_class_id", UUID(as_uuid=True),
                  sa.ForeignKey(f"{CLASSES}.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False,
                  server_default="pending"),
        sa.Column("content", JSONB()),
        sa.Column("file_path", sa.String(length=1000)),
        sa.Column("error", sa.Text()),
        sa.Column("attempt", UUID(as_uuid=True)),
        sa.Column("model", sa.String(length=120)),
        sa.Column("provider", sa.String(length=40)),
        sa.Column("prompt_version", sa.String(length=40)),
        sa.Column("generated_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        # One current material per kind per class. Regeneration replaces the row, so
        # "the PPT for class 4" is never ambiguous.
        sa.UniqueConstraint("planned_class_id", "kind", name="uq_class_material_kind"),
        sa.CheckConstraint(_in("kind", MATERIAL_KINDS), name="ck_class_material_kind"),
        sa.CheckConstraint(
            _in("status", ("pending", "generating", "ready", "failed")),
            name="ck_class_material_status"),
    )
    op.create_index("ix_class_materials_class_id", MATERIALS, ["planned_class_id"])

    # Course delivery settings. All nullable: existing courses have none of them.
    op.add_column("courses", sa.Column("semester", sa.String(length=80)))
    op.add_column("courses", sa.Column("department", sa.String(length=150)))
    op.add_column("courses", sa.Column("start_date", sa.Date()))
    op.add_column("courses", sa.Column("end_date", sa.Date()))
    op.add_column("courses", sa.Column("classes_per_week", sa.Integer()))
    op.add_column("courses", sa.Column("class_duration_minutes", sa.Integer()))
    # Bounded in the database too, so a direct write cannot produce a course claiming
    # forty classes a week or a term that ends before it starts. Written to pass when
    # the columns are null, which is every pre-existing row.
    op.create_check_constraint(
        "ck_courses_classes_per_week", "courses",
        "classes_per_week IS NULL OR classes_per_week BETWEEN 1 AND 21")
    op.create_check_constraint(
        "ck_courses_class_duration", "courses",
        "class_duration_minutes IS NULL OR class_duration_minutes BETWEEN 10 AND 600")
    op.create_check_constraint(
        "ck_courses_term_dates", "courses",
        "start_date IS NULL OR end_date IS NULL OR end_date >= start_date")

    # Official teaching hours from the syllabus document.
    op.add_column("syllabus_units", sa.Column("official_hours", sa.Float()))
    op.add_column("syllabus_topics", sa.Column("official_hours", sa.Float()))

    # A lecture can name the planned class it delivered.
    op.add_column(
        "lectures",
        sa.Column("planned_class_id", UUID(as_uuid=True),
                  sa.ForeignKey(f"{CLASSES}.id", ondelete="SET NULL")),
    )
    op.create_index("ix_lectures_planned_class_id", "lectures", ["planned_class_id"])


def downgrade() -> None:
    op.drop_index("ix_lectures_planned_class_id", table_name="lectures")
    op.drop_column("lectures", "planned_class_id")

    op.drop_column("syllabus_topics", "official_hours")
    op.drop_column("syllabus_units", "official_hours")

    op.drop_constraint("ck_courses_term_dates", "courses", type_="check")
    op.drop_constraint("ck_courses_class_duration", "courses", type_="check")
    op.drop_constraint("ck_courses_classes_per_week", "courses", type_="check")
    for column in ("class_duration_minutes", "classes_per_week", "end_date",
                   "start_date", "department", "semester"):
        op.drop_column("courses", column)

    op.drop_index("ix_class_materials_class_id", table_name=MATERIALS)
    op.drop_table(MATERIALS)
    op.drop_index("ix_planned_class_topics_topic_id", table_name=CLASS_TOPICS)
    op.drop_index("ix_planned_class_topics_class_id", table_name=CLASS_TOPICS)
    op.drop_table(CLASS_TOPICS)
    op.drop_index("ix_planned_classes_plan_id", table_name=CLASSES)
    op.drop_table(CLASSES)
    op.drop_index("uq_teaching_plan_approved_course", table_name=PLANS)
    op.drop_index("ix_teaching_plans_course_id", table_name=PLANS)
    op.drop_table(PLANS)
