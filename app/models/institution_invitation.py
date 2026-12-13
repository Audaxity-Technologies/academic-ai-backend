"""An invitation to join an institution, which the person accepts.

Until now there was no way to put anybody into an institution. Creating one
made exactly one membership — the creator's, as owner — and nothing else in the
API ever made another. Role assignment refused without one ("User does not have
an active membership in this institution"), and its roles were administrative
only, so there was no way to say "Vikram teaches here". The institution feature
was a closed loop around whoever created it, which went unnoticed because the
demo data was written straight into the database.

## Why an invitation rather than an add

The same two reasons as a course invitation, and they are not the same reason.

Joining an institution is a relationship with consequences for the person: the
institution's administrators can then see which courses they teach and whether
their notes reach students. That is something to agree to, not to have done to
you — and `accepted_at` is the record that they did.

And adding by email address leaks. If the response differed for an address that
has an account, anyone able to create an institution could test whether a given
email belongs to a user of the platform. The invitation answers the same way
whoever holds the address, and the membership is created only when somebody
signs in holding it and says yes.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Index, String, func, text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base

INVITE_PENDING = "pending"
INVITE_ACCEPTED = "accepted"
INVITE_DECLINED = "declined"
INVITE_REVOKED = "revoked"
INVITE_STATUSES = (INVITE_PENDING, INVITE_ACCEPTED, INVITE_DECLINED,
                   INVITE_REVOKED)

# The membership role the invitation grants. `owner` is deliberately absent:
# ownership is not something to hand over in an invitation, and an institution
# with two owners by accident is a support call nobody wants.
# Exactly the membership roles this project already has, minus owner.
MEMBER_ROLES = ("member", "administrator")

INVITE_VALID_DAYS = 30


class InstitutionInvitation(Base):
    """One invitation for one address to join one institution."""

    __tablename__ = "institution_invitations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    institution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("institutions.id", ondelete="CASCADE"),
        nullable=False)
    # Stored lowercased. The address is the addressee: an invitation may be
    # written for a teacher who has not signed up yet.
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False,
                                      default="member")
    status: Mapped[str] = mapped_column(String(16), nullable=False,
                                        default=INVITE_PENDING)
    invited_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False)
    responded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    responded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True)

    __table_args__ = (
        CheckConstraint("status IN " + str(INVITE_STATUSES),
                        name="ck_institution_invitations_status"),
        CheckConstraint("role IN " + str(MEMBER_ROLES),
                        name="ck_institution_invitations_role"),
        Index("ix_institution_invitations_institution",
              "institution_id"),
        Index("ix_institution_invitations_email", "email"),
        # One live invitation per address per institution, so an administrator
        # clicking twice does not leave two for the person to answer.
        Index("uq_institution_invitations_pending", "institution_id", "email",
              unique=True, postgresql_where=text("status = 'pending'")),
    )
