"""Add academic contexts, student profiles, bookmarks and notifications

Additive. It creates four new tables and makes exactly one change to an existing table:
a nullable `academic_context_id` column on `courses`, with no default and no backfill, so
every existing course keeps the shape and behaviour it has today. No row is read,
rewritten or removed, and every existing row count is unchanged by this revision.

`academic_contexts` is the one shape that serves schools, coaching institutes and
colleges. Every academic field is nullable, so a grade, a batch and a semester are the
same row with different columns filled in, and nothing hardcodes a grade range, a
semester number, a board or an examination name.

`student_notifications` replaces a placeholder router that returned an empty list to any
caller with no authentication and no storage. Its unique `(user_id, kind, event_key)`
constraint is what makes delivery idempotent, so a student is never told the same thing
twice.

Revision ID: d93c6b4e07a1
Revises: c5f2a9d14b76
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d93c6b4e07a1"
down_revision = "c5f2a9d14b76"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "academic_contexts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("segment", sa.String(length=20), nullable=False),
        sa.Column("institution_name", sa.String(length=255), nullable=True),
        sa.Column("academic_level", sa.String(length=120), nullable=True),
        sa.Column("learning_group", sa.String(length=120), nullable=True),
        sa.Column("academic_period", sa.String(length=120), nullable=True),
        sa.Column("target_examination", sa.String(length=160), nullable=True),
        sa.Column("subject_area", sa.String(length=160), nullable=True),
        sa.Column("academic_year", sa.String(length=40), nullable=True),
        sa.Column("starts_on", sa.Date(), nullable=True),
        sa.Column("ends_on", sa.Date(), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "segment IN ('school', 'coaching', 'college', 'independent')",
            name="ck_academic_contexts_segment",
        ),
        sa.CheckConstraint(
            "starts_on IS NULL OR ends_on IS NULL OR starts_on <= ends_on",
            name="ck_academic_contexts_dates",
        ),
    )
    op.create_index("ix_academic_contexts_owner_id", "academic_contexts", ["owner_id"])
    op.create_index("ix_academic_contexts_segment_level", "academic_contexts",
                    ["segment", "academic_level"])

    # The one change to an existing table: nullable, no default, no backfill.
    op.add_column("courses", sa.Column("academic_context_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_courses_academic_context", "courses",
                          "academic_contexts", ["academic_context_id"], ["id"],
                          ondelete="SET NULL")
    op.create_index("ix_courses_academic_context_id", "courses",
                    ["academic_context_id"])

    op.create_table(
        "student_profiles",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("academic_context_id", sa.Uuid(), nullable=True),
        sa.Column("explanation_style", sa.String(length=20), nullable=True),
        sa.Column("preferred_language", sa.String(length=20), nullable=True),
        sa.Column("daily_study_minutes", sa.Integer(), nullable=True),
        sa.Column("study_reminders", sa.Boolean(), nullable=False),
        sa.Column("revision_reminders", sa.Boolean(), nullable=False),
        sa.Column("result_notifications", sa.Boolean(), nullable=False),
        sa.Column("material_notifications", sa.Boolean(), nullable=False),
        sa.Column("reduce_motion", sa.Boolean(), nullable=False),
        sa.Column("larger_text", sa.Boolean(), nullable=False),
        sa.Column("high_contrast", sa.Boolean(), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["academic_context_id"], ["academic_contexts.id"],
                                ondelete="SET NULL"),
        # The student is the key: one profile each, and none shared.
        sa.PrimaryKeyConstraint("user_id"),
        sa.CheckConstraint(
            "explanation_style IS NULL OR explanation_style IN "
            "('beginner', 'detailed', 'exam_oriented', 'example_based')",
            name="ck_student_profiles_explanation_style",
        ),
        sa.CheckConstraint("daily_study_minutes IS NULL OR "
                           "(daily_study_minutes >= 0 AND daily_study_minutes <= 1440)",
                           name="ck_student_profiles_daily_minutes"),
    )
    op.create_index("ix_student_profiles_academic_context_id", "student_profiles",
                    ["academic_context_id"])

    op.create_table(
        "student_bookmarks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "kind", "target_id",
                            name="uq_student_bookmarks_target"),
        sa.CheckConstraint("kind IN ('note', 'lecture', 'topic', 'question_paper')",
                           name="ck_student_bookmarks_kind"),
    )
    op.create_index("ix_student_bookmarks_user_id", "student_bookmarks", ["user_id"])
    op.create_index("ix_student_bookmarks_course_id", "student_bookmarks", ["course_id"])
    op.create_index("ix_student_bookmarks_owner_created", "student_bookmarks",
                    ["user_id", "created_at"])

    op.create_table(
        "student_notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("event_key", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("link", sa.String(length=500), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        # What makes delivery idempotent.
        sa.UniqueConstraint("user_id", "kind", "event_key",
                            name="uq_student_notifications_event"),
        sa.CheckConstraint(
            "kind IN ('note_approved', 'lecture_added', 'revision_due', "
            "'study_plan_reminder', 'assessment_result', 'exam_approaching')",
            name="ck_student_notifications_kind",
        ),
    )
    op.create_index("ix_student_notifications_user_id", "student_notifications",
                    ["user_id"])
    op.create_index("ix_student_notifications_course_id", "student_notifications",
                    ["course_id"])
    op.create_index("ix_student_notifications_owner_unread", "student_notifications",
                    ["user_id", "read_at", "created_at"])


def downgrade() -> None:
    for name in ("ix_student_notifications_owner_unread",
                 "ix_student_notifications_course_id",
                 "ix_student_notifications_user_id"):
        op.drop_index(name, table_name="student_notifications")
    op.drop_table("student_notifications")
    for name in ("ix_student_bookmarks_owner_created",
                 "ix_student_bookmarks_course_id", "ix_student_bookmarks_user_id"):
        op.drop_index(name, table_name="student_bookmarks")
    op.drop_table("student_bookmarks")
    op.drop_index("ix_student_profiles_academic_context_id",
                  table_name="student_profiles")
    op.drop_table("student_profiles")
    op.drop_index("ix_courses_academic_context_id", table_name="courses")
    op.drop_constraint("fk_courses_academic_context", "courses", type_="foreignkey")
    op.drop_column("courses", "academic_context_id")
    for name in ("ix_academic_contexts_segment_level", "ix_academic_contexts_owner_id"):
        op.drop_index(name, table_name="academic_contexts")
    op.drop_table("academic_contexts")
