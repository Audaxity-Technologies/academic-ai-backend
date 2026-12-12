import time

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.login_throttle import login_throttle
from app.core.security import create_access_token, decode_access_token, hash_password
from app.database.dependencies.auth import bearer_scheme, get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.database.session import SessionLocal
from app.schemas.auth import (
    LoginRequest, PasswordResetCheck, PasswordResetConfirm, PasswordResetRequest,
    TokenResponse,
)
from app.schemas.user import UserCreate, UserResponse
from app.services import password_reset
from app.services.auth_service import AuthService


router = APIRouter(
    prefix="/auth",
    tags=["Auth"],
)


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    request: UserCreate,
    db: Session = Depends(get_db),
):
    return AuthService(db).register(request)


@router.post(
    "/login",
    response_model=TokenResponse,
)
def login(
    request: LoginRequest,
    http_request: Request,
    db: Session = Depends(get_db),
):
    address = http_request.client.host if http_request.client else None
    return AuthService(db).login(request, client_address=address)

@router.post("/refresh", response_model=TokenResponse)
def refresh(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    current_user: User = Depends(get_current_user),
):
    """Exchange a still-valid token for a fresh one.

    The website calls this while it is open, so a session in use does not lapse
    after ACCESS_TOKEN_EXPIRE_MINUTES (a lecture upload after a long class used to
    fail with 401 and lose the recording). It needs a valid token, keeps the
    password stamp, and stops SESSION_MAX_HOURS after the password was typed.
    """
    if not current_user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "User account is inactive")
    payload = decode_access_token(credentials.credentials)
    auth_time = payload.get("auth_time")
    if not isinstance(auth_time, int):
        # Issued before tokens carried it: count from now.
        auth_time = int(time.time())
    if time.time() - auth_time > settings.SESSION_MAX_HOURS * 3600:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"})
    return TokenResponse(access_token=create_access_token(
        str(current_user.id), current_user.password_hash, auth_time=auth_time))


@router.post("/password-reset", status_code=status.HTTP_202_ACCEPTED)
def request_password_reset(body: PasswordResetRequest, http_request: Request,
                           background_tasks: BackgroundTasks,
                           db: Session = Depends(get_db)):
    """Email a reset link, if an account uses this address.

    The answer is the same whether or not one does, and the email is sent after
    the response, so neither the wording nor the timing says which addresses
    have accounts. 503 when this server has no email set up.
    """
    address = http_request.client.host if http_request.client else None
    user_id = password_reset.accept_request(db, body.email, address)
    if user_id is not None:
        background_tasks.add_task(password_reset.send_reset_email, user_id,
                                  SessionLocal)
    return {"detail": "If an account uses that email address, a reset link is "
                      "on its way. Check your inbox and spam folder."}


@router.post("/password-reset/check")
def check_password_reset(body: PasswordResetCheck, db: Session = Depends(get_db)):
    """Whether a reset link still works, and for which account."""
    user = password_reset.user_for_token(db, body.token)
    return {"email": user.email}


@router.post("/password-reset/confirm", response_model=TokenResponse)
def confirm_password_reset(body: PasswordResetConfirm,
                           db: Session = Depends(get_db)):
    """Set a new password from a reset link, and sign in with it.

    The link stops working, as do any others for the account and every session
    signed in under the old password.
    """
    user = password_reset.user_for_token(db, body.token)
    user.password_hash = hash_password(body.new_password)
    db.commit()
    login_throttle.succeeded(user.email)
    return TokenResponse(access_token=create_access_token(
        str(user.id), user.password_hash))
