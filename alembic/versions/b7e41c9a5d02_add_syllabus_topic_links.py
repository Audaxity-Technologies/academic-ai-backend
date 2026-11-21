"""Add syllabus topic continuity links

Carries a student's work across syllabus versions. Additive only: it creates one new
table and touches no existing table, column or row, so no student or syllabus data is
read, rewritten or removed. Downgrade drops only this table, which holds derived links
that confirming a syllabus version can rebuild.

Revision ID: b7e41c9a5d02
Revises: 3c81358a47e2
"""
import sqlalchemy as sa
from alembic import op

revision = "b7e41c9a5d02"
down_revision = "3c81358a47e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "syllabus_topic_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("previous_topic_id", sa.Uuid(), nullable=False),
        sa.Column("current_topic_id", sa.Uuid(), nullable=False),
        sa.Column("method", sa.String(length=20), nullable=False),
        sa.Column("similarity", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["previous_topic_id"], ["syllabus_topics.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["current_topic_id"], ["syllabus_topics.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("previous_topic_id", "current_topic_id",
                            name="uq_syllabus_topic_links_pair"),
        sa.CheckConstraint("previous_topic_id <> current_topic_id",
                           name="ck_syllabus_topic_links_distinct"),
        sa.CheckConstraint("similarity >= 0 AND similarity <= 1",
                           name="ck_syllabus_topic_links_similarity"),
    )
    op.create_index("ix_syllabus_topic_links_course_id", "syllabus_topic_links", ["course_id"])
    op.create_index("ix_syllabus_topic_links_previous_topic_id", "syllabus_topic_links",
                    ["previous_topic_id"])
    op.create_index("ix_syllabus_topic_links_current_topic_id", "syllabus_topic_links",
                    ["current_topic_id"])
    op.create_index("ix_syllabus_topic_links_course_previous", "syllabus_topic_links",
                    ["course_id", "previous_topic_id"])


def downgrade() -> None:
    for name in ("ix_syllabus_topic_links_course_previous",
                 "ix_syllabus_topic_links_current_topic_id",
                 "ix_syllabus_topic_links_previous_topic_id",
                 "ix_syllabus_topic_links_course_id"):
        op.drop_index(name, table_name="syllabus_topic_links")
    op.drop_table("syllabus_topic_links")
