"""Inviting people into an institution, and answering an invitation.

The institution's own routes sit under its id; the person's sit under
`/users/me`, because an invitation reaches somebody who is not yet a member and
so cannot be found inside the institution they are being asked to join.
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, EmailStr
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.services.institution_invitation_service import (
    InstitutionInvitationService,
)

router = APIRouter(tags=["Institution people"])


class InviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    # Owner is absent on purpose: ownership is not handed over by invitation.
    role: str = "member"


class InvitationResponse(BaseModel):
    """The institution's view: the address invited and what became of it.

    Carries nothing about the person holding the address — not a name, not a
    user id, not whether an account exists. The administrator typed the
    address, so returning it tells them nothing new, and anything more would
    re-open the hole this feature closes.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    institution_id: UUID
    email: str
    role: str
    status: str
    created_at: datetime
    expires_at: datetime
    responded_at: datetime | None = None


class MyInvitation(BaseModel):
    """The invited person's view: which institution, and as what."""

    id: UUID
    institution_id: UUID
    institution: str
    role: str
    created_at: datetime
    expires_at: datetime


@router.post("/institutions/{institution_id}/invitations",
             response_model=InvitationResponse,
             status_code=status.HTTP_202_ACCEPTED)
def invite_to_institution(institution_id: UUID, body: InviteRequest,
                          db: Session = Depends(get_db),
                          user: User = Depends(get_current_user)):
    """Invite an address to join. The person becomes a member by accepting.

    202, not 201: nobody has joined by this call.
    """
    return InstitutionInvitationService(db).invite(
        institution_id, user, str(body.email), body.role)


@router.get("/institutions/{institution_id}/invitations",
            response_model=list[InvitationResponse])
def institution_invitations(institution_id: UUID,
                            db: Session = Depends(get_db),
                            user: User = Depends(get_current_user)):
    """Who has been invited, and what became of each invitation."""
    return InstitutionInvitationService(db).for_institution(institution_id, user)


@router.delete("/institutions/{institution_id}/invitations/{invitation_id}",
               response_model=InvitationResponse)
def revoke_institution_invitation(institution_id: UUID, invitation_id: UUID,
                                  db: Session = Depends(get_db),
                                  user: User = Depends(get_current_user)):
    """Withdraw an invitation nobody has answered."""
    return InstitutionInvitationService(db).revoke(
        institution_id, user, invitation_id)


@router.get("/users/me/institution-invitations",
            response_model=list[MyInvitation])
def my_institution_invitations(db: Session = Depends(get_db),
                               user: User = Depends(get_current_user)):
    """Institutions waiting for this person's answer.

    Matched on their own address, so an invitation written before they signed
    up appears as soon as they do.
    """
    return InstitutionInvitationService(db).waiting_for(user)


@router.post("/users/me/institution-invitations/{invitation_id}/accept")
def accept_institution_invitation(invitation_id: UUID,
                                  db: Session = Depends(get_db),
                                  user: User = Depends(get_current_user)):
    """Join the institution. This is where a membership is made."""
    membership = InstitutionInvitationService(db).accept(invitation_id, user)
    return {"institution_id": str(membership.institution_id),
            "role": membership.role, "status": membership.status}


@router.post("/users/me/institution-invitations/{invitation_id}/decline")
def decline_institution_invitation(invitation_id: UUID,
                                   db: Session = Depends(get_db),
                                   user: User = Depends(get_current_user)):
    """Refuse. The institution sees that it was answered."""
    invitation = InstitutionInvitationService(db).decline(invitation_id, user)
    return {"status": invitation.status}
