"""An invitation for one person to join one course, which they accept or decline.

Enrolment used to be a teacher typing an email address and the student simply
appearing in the course. Two things were wrong with that, and only one of them is
about consent.

The privacy one: the endpoint answered differently depending on whether the email
had an account, and a successful call returned the person's full name. Anyone who
could create a teacher account could therefore test whether an address belongs to
a user of the platform and learn the name behind it. An invitation closes that,
because the answer no longer depends on who the address belongs to: a pending
invitation is written whatever happens, and whether anyone can act on it is
decided later, when a signed-in person claims it.

The consent one: being added to a course means a teacher can see what you study
and how you are doing. That is a relationship a person should enter, not one that
can be done to them. `accepted_at` is the record that they did.

The invitation is addressed to an email, not to a user id, so a teacher can invite
someone who has not signed up yet. It is claimed by whoever proves they hold that
address by signing in with it, and the institution rule is enforced at that moment
rather than at invitation time — the same rule as before, applied where it cannot
leak.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Index, String, func, text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base

INVITATION_PENDING = "pending"
INVITATION_ACCEPTED = "accepted"
INVITATION_DECLINED = "declined"
INVITATION_REVOKED = "revoked"

INVITATION_STATUSES = (
    INVITATION_PENDING,
    INVITATION_ACCEPTED,
    INVITATION_DECLINED,
    INVITATION_REVOKED,
)

# How long an unanswered invitation stays claimable. A term is the natural unit:
# an invitation to a course that finished months ago should not still enrol anyone.
INVITATION_VALID_DAYS = 90


class CourseInvitation(Base):
    """One invitation to one email address to join one course."""

    __tablename__ = "course_invitations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    course_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False)
    # Stored lowercased and stripped. The address is the addressee: an invitation
    # may be written for someone who has no account yet, and is claimed by whoever
    # signs in holding it.
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    invited_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=INVITATION_PENDING)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False)
    # When the invitation stopped being pending, whichever way it went. Kept for
    # every outcome, not only acceptance: a teacher asking "did they ever reply"
    # needs to tell a decline from silence.
    responded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # Who answered it. Null until answered, and null for a revoked invitation,
    # which the teacher ended rather than the student.
    responded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN " + str(INVITATION_STATUSES),
            name="ck_course_invitations_status",
        ),
        Index("ix_course_invitations_course_id", "course_id"),
        # Invitations are looked up by the signed-in person's own address.
        Index("ix_course_invitations_email", "email"),
        # One live invitation per address per course, so a teacher clicking twice
        # does not create a second one the student has to answer separately. Past
        # invitations are kept, so this is partial rather than a plain unique key.
        Index(
            "uq_course_invitations_pending",
            "course_id", "email",
            unique=True,
            postgresql_where=text("status = '%s'" % INVITATION_PENDING),
        ),
    )
