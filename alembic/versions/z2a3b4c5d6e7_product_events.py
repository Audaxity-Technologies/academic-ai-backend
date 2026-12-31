"""Product events: what people do, without who they are.

Revision ID: z2a3b4c5d6e7
Revises: y1f2a3b4c5d6
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "z2a3b4c5d6e7"
down_revision = "y1f2a3b4c5d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "product_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(40), nullable=False),
        sa.Column("actor", sa.String(32), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("institution_id", postgresql.UUID(as_uuid=True)),
        sa.Column("path", sa.String(120)),
        sa.Column("properties", postgresql.JSONB, nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )
    op.create_index("ix_product_events_actor", "product_events", ["actor"])
    op.create_index("ix_product_events_name_created", "product_events", ["name", "created_at"])
    op.create_index("ix_product_events_institution_created", "product_events",
                    ["institution_id", "created_at"])


def downgrade() -> None:
    op.drop_table("product_events")
