import time

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_access_token, decode_access_token
from app.database.dependencies.auth import bearer_scheme, get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, TokenResponse
from app.schemas.user import UserCreate, UserResponse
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
