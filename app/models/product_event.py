"""What people do in the product, recorded so it can be improved.

Kept deliberately thin. An event is a name from a fixed list, the screen it
happened on as a route pattern (/courses/:id, never the id), and a few small
properties from a fixed list. There is no free text, no content and no email.
The person is stored as `actor`, a keyed hash of their id: enough to count
people and follow a funnel, not enough to look anyone up without the server's
secret. Rows older than ANALYTICS_RETENTION_DAYS are deleted
(scripts/purge_expired_media.py).
"""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


class ProductEvent(Base):
    __tablename__ = "product_events"
    __table_args__ = (
        Index("ix_product_events_name_created", "name", "created_at"),
        Index("ix_product_events_institution_created", "institution_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(40), nullable=False)
    actor: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    # An organisation, not a person; lets an institution see its own use.
    institution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    path: Mapped[str | None] = mapped_column(String(120))
    properties: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=func.now())
