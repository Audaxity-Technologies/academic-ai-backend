"""Password recovery: reset links by email, or from an institution administrator.

A reset link carries a signed token, not a row in the database:

- It is signed with a key derived from JWT_SECRET_KEY for this one purpose, so
  it can never be used as a sign-in token, nor a sign-in token as a reset link.
- It carries the stamp of the password it was issued under (`password_stamp`).
  Setting a new password changes the stamp, so a link works once, and every
  other link for that account, and every signed-in session, stops working too.
- It expires: RESET_LINK_MINUTES for an emailed link, ADMIN_RESET_LINK_HOURS for
  one an administrator passes on by hand.

The token travels in the link's #fragment, which browsers never send to a
server, so it does not land in access logs or Referer headers.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.ai_allowance import SlidingWindow
from app.core.config import settings
from app.core.security import password_stamp
from app.models.institution import (
    MEMBERSHIP_ACTIVE, ROLE_MEMBER, InstitutionMembership,
)
from app.models.user import User
from app.services.email_sender import email_configured, send_email

logger = logging.getLogger(__name__)

PURPOSE = "password-reset"
INVALID_LINK = ("This reset link has expired or was already used. "
                "Ask for a new one.")

# Requests for an emailed link. Past the per-email limit requests are quietly
# dropped (answering differently would say the address has an account); past
# the per-address limit the caller is told to wait.
REQUESTS_PER_EMAIL = 3
REQUESTS_PER_ADDRESS = 20
REQUEST_WINDOW_SECONDS = 15 * 60
email_window = SlidingWindow(REQUESTS_PER_EMAIL, REQUEST_WINDOW_SECONDS)
address_window = SlidingWindow(REQUESTS_PER_ADDRESS, REQUEST_WINDOW_SECONDS)


def _signing_key() -> bytes:
    return hmac.new(settings.JWT_SECRET_KEY.encode(), PURPOSE.encode(),
                    hashlib.sha256).digest()


def issue_token(user: User, lifetime: timedelta) -> tuple[str, datetime]:
    expires = datetime.now(timezone.utc) + lifetime
    token = jwt.encode(
        {"sub": str(user.id), "purpose": PURPOSE,
         "pwd": password_stamp(user.password_hash), "exp": expires},
        _signing_key(), algorithm="HS256")
    return token, expires


def reset_link(token: str) -> str:
    return f"{settings.PUBLIC_APP_URL.rstrip('/')}/reset-password#token={token}"


def user_for_token(db: Session, token: str) -> User:
    """The account a reset token is for, or 400 if it is not (or no longer) valid."""
    try:
        claims = jwt.decode(token, _signing_key(), algorithms=["HS256"])
        if claims.get("purpose") != PURPOSE:
            raise ValueError("wrong purpose")
        user = db.get(User, uuid.UUID(str(claims.get("sub"))))
    except Exception:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, INVALID_LINK)
    if (user is None or not user.is_active or not hmac.compare_digest(
            str(claims.get("pwd")), password_stamp(user.password_hash))):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, INVALID_LINK)
    return user


# ---------------------------------------------------------------- by email

def _email_body(user: User, link: str) -> str:
    minutes = settings.RESET_LINK_MINUTES
    return (
        f"Hello {user.full_name},\n\n"
        "Someone asked to reset the password for your Audaxity account. "
        "To choose a new password, open this link:\n\n"
        f"{link}\n\n"
        f"The link works once and expires in {minutes} minutes.\n\n"
        "If you did not ask for this, ignore this email: your password stays "
        "the same.\n")


def send_reset_email(user_id: uuid.UUID, db_factory) -> None:
    """Background task: email a reset link. Failures are logged, never raised."""
    db = db_factory()
    try:
        user = db.get(User, user_id)
        if user is None or not user.is_active:
            return
        token, _ = issue_token(
            user, timedelta(minutes=settings.RESET_LINK_MINUTES))
        send_email(user.email, "Reset your Audaxity password",
                   _email_body(user, reset_link(token)))
        logger.info("Password reset email sent to user %s", user.id)
    except Exception:
        logger.exception("Could not send the password reset email to user %s",
                         user_id)
    finally:
        db.close()


def accept_request(db: Session, email: str, client_address: str | None) -> uuid.UUID | None:
    """Check limits for a reset request. Returns whom to email, if anyone."""
    if not email_configured():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Email is not set up on this server, so a reset link cannot be sent. "
            "Ask your institution administrator or teacher for a reset link.")
    if client_address:
        wait = address_window.take(client_address)
        if wait:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many reset requests. Try again in a few minutes.",
                headers={"Retry-After": str(wait)})
    if email_window.take(email.strip().lower()):
        return None
    user = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    if user is None or not user.is_active:
        return None
    return user.id


# ----------------------------------------------- by institution administrator

def admin_reset_link(db: Session, institution_id: uuid.UUID, admin: User,
                     email: str) -> dict:
    """A reset link for a member, for an owner or administrator to pass on.

    Only plain members of this institution qualify. An owner or administrator,
    here or anywhere else, recovers their account by email: otherwise an
    administrator of one institution could take over the account of someone
    who runs another.
    """
    user = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    membership = None
    if user is not None:
        membership = db.scalar(select(InstitutionMembership).where(
            InstitutionMembership.institution_id == institution_id,
            InstitutionMembership.user_id == user.id,
            InstitutionMembership.status == MEMBERSHIP_ACTIVE))
    if user is None or membership is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "No active member of this institution uses that email address.")
    if user.id == admin.id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "To change your own password, use your profile page.")
    if not user.is_active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "That account is inactive.")
    runs_somewhere = db.scalar(select(InstitutionMembership.id).where(
        InstitutionMembership.user_id == user.id,
        InstitutionMembership.status == MEMBERSHIP_ACTIVE,
        InstitutionMembership.role != ROLE_MEMBER).limit(1))
    if membership.role != ROLE_MEMBER or runs_somewhere is not None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "This person administers an institution, so they must reset their "
            "password by email.")
    token, expires = issue_token(
        user, timedelta(hours=settings.ADMIN_RESET_LINK_HOURS))
    logger.info("User %s issued a password reset link for user %s "
                "(institution %s)", admin.id, user.id, institution_id)
    return {"link": reset_link(token), "expires_at": expires,
            "full_name": user.full_name, "email": user.email}
