"""Notifications belonging to the authenticated student.

This replaces a placeholder that answered every caller with an empty list, took no
authentication and stored nothing. Every route here requires a token and reads only that
user's rows, so a notification identifier from someone else's account is simply not
found.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.student_experience import NotificationList, NotificationResponse
from app.services.student_notification_service import (
    list_notifications, mark_all_read, mark_read,
)

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("", response_model=NotificationList)
def notifications(unread_only: bool = False, limit: int = Query(50, ge=1, le=100),
                  offset: int = Query(0, ge=0), db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    """This student's notifications, brought up to date before they are listed."""
    return list_notifications(db, user, unread_only=unread_only, limit=limit,
                              offset=offset)


@router.post("/{notification_id}/read", response_model=NotificationResponse)
def read(notification_id: UUID, db: Session = Depends(get_db),
         user: User = Depends(get_current_user)):
    return mark_read(db, user, notification_id)


@router.post("/read-all")
def read_all(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"marked_read": mark_all_read(db, user)}
