import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

import hmac

from app.core.security import decode_access_token, password_stamp
from app.database.dependencies.database import get_db
from app.models.user import User
from app.repositories.user_repository import UserRepository


bearer_scheme = HTTPBearer()


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    return authenticate_token(db, credentials.credentials)


def authenticate_token(db: Session, token: str) -> User:
    """The same checks, for a caller that is not an HTTP request.

    A browser cannot set an Authorization header on a WebSocket, and a token in
    the URL would be written into every access log and proxy trace it passes
    through. The live tutor therefore sends its token as the first frame on the
    socket and calls this. Splitting it out rather than copying it is the point:
    the password-stamp and inactive-account checks below are security behaviour
    that must not be allowed to drift between two call sites.
    """
    try:
        payload = decode_access_token(token)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    subject = payload.get("sub")

    if not subject:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user_id = uuid.UUID(subject)
    except (ValueError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid user identifier in access token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = UserRepository(db).get_by_id(user_id)

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # A token issued under an earlier password no longer counts. Tokens from
    # before stamps existed carry none and are accepted until they expire (at
    # most ACCESS_TOKEN_EXPIRE_MINUTES), so no one is signed out by the change.
    stamp = payload.get("pwd")
    if stamp is not None and not hmac.compare_digest(
        str(stamp), password_stamp(user.password_hash)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your password was changed. Sign in again with the new one.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    return user