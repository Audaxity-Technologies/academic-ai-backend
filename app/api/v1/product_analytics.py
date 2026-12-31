"""Onboarding checklists and product analytics.

POST /events         the browser reports what was used (see product_analytics.EVENTS)
GET  /onboarding     this person's next steps, worked out from what they have done
GET  /product-analytics/summary
                     platform-wide for a platform administrator; one institution's
                     own use for that institution's owner or administrators
"""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import UserRole
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.institution import MEMBERSHIP_ACTIVE, InstitutionMembership
from app.models.user import User
from app.services import product_analytics

router = APIRouter(tags=["Product analytics"])


class EventIn(BaseModel):
    name: str = Field(max_length=40)
    path: str | None = Field(default=None, max_length=500)
    properties: dict[str, str] | None = None


class EventBatch(BaseModel):
    events: list[EventIn] = Field(max_length=product_analytics.MAX_PER_BATCH)


@router.post("/events", status_code=status.HTTP_202_ACCEPTED)
def record_events(batch: EventBatch, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    kept = product_analytics.record_events(db, user, [e.model_dump() for e in batch.events])
    return {"accepted": kept}


@router.get("/onboarding")
def get_onboarding(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return product_analytics.onboarding(db, user)


@router.get("/product-analytics/summary")
def get_summary(days: Literal["7", "30", "90"] = "30", institution_id: UUID | None = None,
                db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if institution_id is None:
        if user.role != UserRole.ADMIN:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                "Platform analytics are for platform administrators.")
    elif user.role != UserRole.ADMIN and db.scalar(select(InstitutionMembership.id).where(
            InstitutionMembership.institution_id == institution_id,
            InstitutionMembership.user_id == user.id,
            InstitutionMembership.status == MEMBERSHIP_ACTIVE,
            InstitutionMembership.role.in_(("owner", "administrator")))) is None:
        # Not found rather than forbidden: whether an institution exists is not
        # something an outsider gets to learn here.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Institution not found")
    return product_analytics.summary(db, int(days), institution_id)
