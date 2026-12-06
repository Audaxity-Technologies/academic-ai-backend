from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.security import create_access_token, hash_password, verify_password
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.auth import TokenResponse
from app.schemas.user import PasswordChange, ProfileUpdate, UserResponse


router = APIRouter(
    prefix="/users",
    tags=["Users"],
)


@router.get(
    "/me",
    response_model=UserResponse,
)
def get_current_user_profile(
    current_user: User = Depends(get_current_user),
):
    return current_user


@router.patch("/me", response_model=UserResponse)
def update_current_user(
    body: ProfileUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Change your own display name. Email and role are not self-service."""
    name = " ".join(body.full_name.split())
    if not name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "Enter your name.")
    current_user.full_name = name
    db.commit()
    db.refresh(current_user)
    return current_user


@router.post("/me/password", response_model=TokenResponse)
def change_password(
    body: PasswordChange,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Change your own password, proving the current one first.

    Every other session ends: tokens carry a stamp of the password they were
    issued under (`password_stamp`). The answer is a fresh token, so the device
    that made the change stays signed in.

    A wrong current password is a 400, not a 401: the session itself is valid, and
    the interface treats a 401 as "signed out" and would send the person to sign in.
    """
    if not verify_password(body.current_password, current_user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Your current password is not correct.")
    if body.new_password == body.current_password:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "Choose a password different from your current one.")
    current_user.password_hash = hash_password(body.new_password)
    db.commit()
    return TokenResponse(
        access_token=create_access_token(str(current_user.id),
                                         current_user.password_hash),
    )
