"""What an invitation looks like to each side of it."""
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr


class InvitationCreate(BaseModel):
    email: EmailStr


class InvitationResponse(BaseModel):
    """The teacher's view: the address they invited and what became of it.

    Deliberately carries nothing about the person who holds the address — not a
    name, not a user id, not whether an account exists. The teacher typed the
    address, so returning it tells them nothing they did not already know, and
    anything more would re-open the hole this feature exists to close.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    status: str
    created_at: datetime
    expires_at: datetime
    responded_at: datetime | None = None


class InvitationForMe(BaseModel):
    """The invited person's view: which course, and who asked."""

    id: UUID
    course_id: UUID
    course_name: str
    course_code: str | None = None
    invited_by: str
    created_at: datetime
    expires_at: datetime
