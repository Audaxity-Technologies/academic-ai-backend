"""Add question-to-topic mappings and per-topic student mastery

Additive only. It creates two new tables and touches no existing table, column or row:
no practice exam, answer, flashcard, syllabus topic or user row is read, rewritten or
removed, so every existing row count is unchanged by this revision.

`question_topic_mappings` records which syllabus topic a stored question is about and
who decided that, beside the exam's JSONB payload rather than inside it. A database
check constraint refuses an `ai_generated` row in the `authoritative` state, so a model's
guess cannot reach mastery without a teacher approving it.

`topic_mastery` is a materialisation of a replay of the graded answers already stored on
`practice_exams.result`. It copies no answer, and dropping it loses nothing that a
recompute cannot rebuild.

Revision ID: c5f2a9d14b76
Revises: b7e41c9a5d02
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c5f2a9d14b76"
down_revision = "b7e41c9a5d02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "question_topic_mappings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("question_index", sa.Integer(), nullable=False),
        sa.Column("topic_id", sa.Uuid(), nullable=False),
        sa.Column("provenance", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["topic_id"], ["syllabus_topics.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_kind", "source_id", "question_index",
                            name="uq_question_topic_mappings_question"),
        sa.CheckConstraint("question_index >= 0",
                           name="ck_question_topic_mappings_index"),
        sa.CheckConstraint("confidence >= 0 AND confidence <= 1",
                           name="ck_question_topic_mappings_confidence"),
        sa.CheckConstraint(
            "provenance IN ('quiz_metadata', 'teacher_assigned', 'ai_generated', "
            "'teacher_approved')",
            name="ck_question_topic_mappings_provenance",
        ),
        sa.CheckConstraint(
            "status IN ('authoritative', 'provisional', 'rejected')",
            name="ck_question_topic_mappings_status",
        ),
        sa.CheckConstraint(
            "provenance <> 'ai_generated' OR status <> 'authoritative'",
            name="ck_question_topic_mappings_ai_not_authoritative",
        ),
    )
    op.create_index("ix_question_topic_mappings_course_id", "question_topic_mappings",
                    ["course_id"])
    op.create_index("ix_question_topic_mappings_source_id", "question_topic_mappings",
                    ["source_id"])
    op.create_index("ix_question_topic_mappings_topic_id", "question_topic_mappings",
                    ["topic_id"])
    op.create_index("ix_question_topic_mappings_course_topic", "question_topic_mappings",
                    ["course_id", "topic_id"])
    op.create_index("ix_question_topic_mappings_course_status", "question_topic_mappings",
                    ["course_id", "status"])

    op.create_table(
        "topic_mastery",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("syllabus_document_id", sa.Uuid(), nullable=True),
        sa.Column("topic_id", sa.Uuid(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("correct", sa.Integer(), nullable=False),
        sa.Column("incorrect", sa.Integer(), nullable=False),
        sa.Column("distinct_questions", sa.Integer(), nullable=False),
        sa.Column("weighted_credit", sa.Float(), nullable=False),
        sa.Column("weighted_total", sa.Float(), nullable=False),
        sa.Column("estimated_mastery", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("demonstrated_mastery", sa.Float(), nullable=False),
        sa.Column("demonstrated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ease", sa.Integer(), nullable=False),
        sa.Column("repetitions", sa.Integer(), nullable=False),
        sa.Column("interval_days", sa.Integer(), nullable=False),
        sa.Column("next_review_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["syllabus_document_id"], ["syllabus_documents.id"],
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["topic_id"], ["syllabus_topics.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("estimated_mastery >= 0 AND estimated_mastery <= 1",
                           name="ck_topic_mastery_estimate"),
        sa.CheckConstraint("demonstrated_mastery >= 0 AND demonstrated_mastery <= 1",
                           name="ck_topic_mastery_demonstrated"),
        sa.CheckConstraint("confidence >= 0 AND confidence <= 1",
                           name="ck_topic_mastery_confidence"),
        sa.CheckConstraint("attempts >= 0 AND correct >= 0 AND incorrect >= 0 "
                           "AND distinct_questions >= 0",
                           name="ck_topic_mastery_counts"),
    )
    op.create_index("ix_topic_mastery_user_id", "topic_mastery", ["user_id"])
    op.create_index("ix_topic_mastery_course_id", "topic_mastery", ["course_id"])
    op.create_index("ix_topic_mastery_syllabus_document_id", "topic_mastery",
                    ["syllabus_document_id"])
    op.create_index("ix_topic_mastery_topic_id", "topic_mastery", ["topic_id"])
    op.create_index("ix_topic_mastery_course_topic", "topic_mastery",
                    ["course_id", "topic_id"])
    op.create_index("ix_topic_mastery_owner_due", "topic_mastery",
                    ["user_id", "course_id", "next_review_at"])
    # One row per student, course, version and topic. A plain unique constraint would
    # not deduplicate the legacy scope, where the version is NULL, so each scope gets
    # its own partial unique index.
    op.create_index("uq_topic_mastery_versioned", "topic_mastery",
                    ["user_id", "course_id", "syllabus_document_id", "topic_id"],
                    unique=True,
                    postgresql_where=sa.text("syllabus_document_id IS NOT NULL"))
    op.create_index("uq_topic_mastery_legacy", "topic_mastery",
                    ["user_id", "course_id", "topic_id"], unique=True,
                    postgresql_where=sa.text("syllabus_document_id IS NULL"))


def downgrade() -> None:
    for name in ("uq_topic_mastery_legacy", "uq_topic_mastery_versioned",
                 "ix_topic_mastery_owner_due", "ix_topic_mastery_course_topic",
                 "ix_topic_mastery_topic_id", "ix_topic_mastery_syllabus_document_id",
                 "ix_topic_mastery_course_id", "ix_topic_mastery_user_id"):
        op.drop_index(name, table_name="topic_mastery")
    op.drop_table("topic_mastery")
    for name in ("ix_question_topic_mappings_course_status",
                 "ix_question_topic_mappings_course_topic",
                 "ix_question_topic_mappings_topic_id",
                 "ix_question_topic_mappings_source_id",
                 "ix_question_topic_mappings_course_id"):
        op.drop_index(name, table_name="question_topic_mappings")
    op.drop_table("question_topic_mappings")
