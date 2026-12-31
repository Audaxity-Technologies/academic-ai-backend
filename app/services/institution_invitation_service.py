"""Inviting someone into an institution, and their answer.

The rule that decides everything here: **inviting asks nothing about the
address.** It does not look the email up, so it cannot answer differently for an
address that has an account, and it returns nothing about whoever holds it. The
membership is created later, when a signed-in person claims the invitation by
holding that address — which is also the moment they agree to it.

Owner is not an invitable role. Ownership is not something to hand over in an
invitation, and an institution with two owners by accident is a support call
nobody wants.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.institution import (
    MEMBERSHIP_ACTIVE,
    MEMBERSHIP_SUSPENDED,
    ROLE_ADMINISTRATOR,
    ROLE_OWNER,
    Institution,
    InstitutionMembership,
)
from app.models.institution_invitation import (
    INVITE_ACCEPTED,
    INVITE_DECLINED,
    INVITE_PENDING,
    INVITE_REVOKED,
    INVITE_VALID_DAYS,
    MEMBER_ROLES,
    InstitutionInvitation,
)
from app.models.user import User

NOT_FOUND = "That invitation is no longer available."
NOT_ALLOWED = "Only an owner or administrator can invite people to an institution."
ALREADY_IN = "You are already a member of this institution."
BAD_ROLE = "Invite someone as a member or an administrator."


def _normalise(email: str) -> str:
    return email.strip().lower()


class InstitutionInvitationService:
    def __init__(self, db: Session):
        self.db = db

    # -- the institution's side -------------------------------------------

    def invite(self, institution_id: UUID, inviter: User, email: str,
               role: str = "member") -> InstitutionInvitation:
        """Record an invitation. Says nothing about who holds the address."""
        self._must_administer(institution_id, inviter)
        if role not in MEMBER_ROLES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, BAD_ROLE)
        address = _normalise(email)

        existing = self.db.scalar(select(InstitutionInvitation).where(
            InstitutionInvitation.institution_id == institution_id,
            InstitutionInvitation.email == address,
            InstitutionInvitation.status == INVITE_PENDING))
        if existing is not None:
            # Inviting again renews one about to lapse and is how an
            # administrator recovers from "I never got it". It must not create
            # a second invitation to answer.
            existing.role = role
            existing.expires_at = self._expiry()
            existing.invited_by_id = inviter.id
            self.db.commit()
            return existing

        invitation = InstitutionInvitation(
            institution_id=institution_id, email=address, role=role,
            status=INVITE_PENDING, invited_by_id=inviter.id,
            expires_at=self._expiry())
        self.db.add(invitation)
        self.db.commit()
        self.db.refresh(invitation)
        return invitation

    def for_institution(self, institution_id: UUID,
                        asker: User) -> list[InstitutionInvitation]:
        self._must_administer(institution_id, asker)
        return list(self.db.scalars(
            select(InstitutionInvitation)
            .where(InstitutionInvitation.institution_id == institution_id)
            .order_by(InstitutionInvitation.created_at.desc())))

    def revoke(self, institution_id: UUID, asker: User,
               invitation_id: UUID) -> InstitutionInvitation:
        self._must_administer(institution_id, asker)
        invitation = self.db.scalar(select(InstitutionInvitation).where(
            InstitutionInvitation.id == invitation_id,
            InstitutionInvitation.institution_id == institution_id,
            InstitutionInvitation.status == INVITE_PENDING))
        if invitation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
        invitation.status = INVITE_REVOKED
        invitation.responded_at = datetime.now(UTC)
        self.db.commit()
        return invitation

    # -- the invited person's side ----------------------------------------

    def waiting_for(self, user: User) -> list[dict]:
        """Live invitations addressed to this person, with who is asking."""
        rows = self.db.scalars(
            select(InstitutionInvitation)
            .where(InstitutionInvitation.email == _normalise(user.email),
                   InstitutionInvitation.status == INVITE_PENDING,
                   InstitutionInvitation.expires_at > datetime.now(UTC))
            .order_by(InstitutionInvitation.created_at.desc())).all()
        out = []
        for row in rows:
            institution = self.db.get(Institution, row.institution_id)
            if institution is None:
                continue
            out.append({
                "id": row.id,
                "institution_id": institution.id,
                "institution": institution.name,
                "role": row.role,
                "created_at": row.created_at,
                "expires_at": row.expires_at,
            })
        return out

    def accept(self, invitation_id: UUID, user: User) -> InstitutionMembership:
        """Join. This is the only place a membership is created by a person."""
        invitation = self._claimable(invitation_id, user)
        existing = self.db.scalar(select(InstitutionMembership).where(
            InstitutionMembership.institution_id == invitation.institution_id,
            InstitutionMembership.user_id == user.id))
        if existing is not None:
            # Already in, perhaps added before invitations existed. Answer the
            # invitation rather than refusing: the outcome they asked for is
            # already true.
            # A suspension outranks any invitation sent before it: otherwise a
            # member suspended while an older invitation was still open could let
            # themselves back in. An invitation sent after the suspension is the
            # administrator deciding to have them back.
            if existing.status == MEMBERSHIP_SUSPENDED and not (
                    existing.updated_at and invitation.created_at
                    and invitation.created_at > existing.updated_at):
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN,
                    "Your membership of this institution is suspended. Ask an "
                    "administrator to invite you again.")
            invitation.status = INVITE_ACCEPTED
            invitation.responded_at = datetime.now(UTC)
            invitation.responded_by_id = user.id
            if existing.status != MEMBERSHIP_ACTIVE:
                existing.status = MEMBERSHIP_ACTIVE
            self.db.commit()
            return existing

        membership = InstitutionMembership(
            institution_id=invitation.institution_id, user_id=user.id,
            role=invitation.role, status=MEMBERSHIP_ACTIVE)
        self.db.add(membership)
        invitation.status = INVITE_ACCEPTED
        invitation.responded_at = datetime.now(UTC)
        invitation.responded_by_id = user.id
        self.db.commit()
        self.db.refresh(membership)
        return membership

    def decline(self, invitation_id: UUID, user: User) -> InstitutionInvitation:
        invitation = self._claimable(invitation_id, user)
        invitation.status = INVITE_DECLINED
        invitation.responded_at = datetime.now(UTC)
        invitation.responded_by_id = user.id
        self.db.commit()
        return invitation

    # -- shared ------------------------------------------------------------

    def _claimable(self, invitation_id: UUID,
                   user: User) -> InstitutionInvitation:
        """The invitation, if it is this person's to answer.

        One belonging to someone else is reported as missing rather than as
        forbidden: "that is not yours" would confirm it exists.
        """
        invitation = self.db.scalar(select(InstitutionInvitation).where(
            InstitutionInvitation.id == invitation_id,
            InstitutionInvitation.email == _normalise(user.email),
            InstitutionInvitation.status == INVITE_PENDING))
        if invitation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
        expires = invitation.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if expires <= datetime.now(UTC):
            raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
        return invitation

    def _must_administer(self, institution_id: UUID, user: User) -> None:
        membership = self.db.scalar(select(InstitutionMembership).where(
            InstitutionMembership.institution_id == institution_id,
            InstitutionMembership.user_id == user.id,
            InstitutionMembership.status == MEMBERSHIP_ACTIVE))
        if membership is None or membership.role not in (ROLE_OWNER,
                                                         ROLE_ADMINISTRATOR):
            raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_ALLOWED)

    @staticmethod
    def _expiry() -> datetime:
        return datetime.now(UTC) + timedelta(days=INVITE_VALID_DAYS)
