import secrets
from functools import lru_cache

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.security import (
    create_access_token,
    hash_password,
    verify_password,
)
from app.core.login_throttle import login_throttle
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.schemas.auth import LoginRequest, TokenResponse
from app.schemas.user import UserCreate


@lru_cache(maxsize=1)
def _unknown_user_hash() -> str:
    """A hash no password matches, checked when the email has no account."""
    return hash_password(secrets.token_urlsafe(32))


class AuthService:
    def __init__(self, db: Session):
        self.db = db
        self.user_repository = UserRepository(db)

    def register(self, request: UserCreate) -> User:
        existing_user = self.user_repository.get_by_email(request.email)

        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email already registered",
            )

        user = User(
            email=request.email.strip().lower(),
            password_hash=hash_password(request.password),
            full_name=request.full_name,
            role=request.role,
            is_active=True,
        )

        self.user_repository.create(user)
        self.db.commit()
        self.db.refresh(user)

        return user

    def login(self, request: LoginRequest, client_address: str | None = None) -> TokenResponse:
        wait = login_throttle.retry_after(request.email, client_address)
        if wait:
            minutes = max(1, -(-wait // 60))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=("Too many sign-in attempts. Try again in "
                        f"{minutes} minute{'s' if minutes != 1 else ''}."),
                headers={"Retry-After": str(wait)},
            )
        user = self.user_repository.get_by_email(request.email)

        # An unknown email still pays for one hash check, so the response time does
        # not reveal which addresses have accounts.
        stored_hash = user.password_hash if user is not None else _unknown_user_hash()
        if not verify_password(request.password, stored_hash) or user is None:
            login_throttle.failed(request.email, client_address)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
                headers={"WWW-Authenticate": "Bearer"},
            )

        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User account is inactive",
            )

        login_throttle.succeeded(request.email)
        access_token = create_access_token(str(user.id), user.password_hash)

        return TokenResponse(
            access_token=access_token,
            token_type="bearer",
        )