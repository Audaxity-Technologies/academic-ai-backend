from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.security import create_access_token, hash_password, verify_password
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.auth import TokenResponse
from app.schemas.user import (
    AccountDeletion, PasswordChange, ProfileUpdate, UserResponse,
)
from app.services.account_data_service import AccountDataService, WRONG_PASSWORD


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


@router.get("/me/export")
def export_my_data(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Everything this platform holds about the signed-in person, as JSON.

    Served as a download rather than shown in the interface: it is a record to
    keep, and some of it — a term of tutor conversations — is far too long to
    read on a page.
    """
    data = AccountDataService(db).export(current_user)
    return JSONResponse(
        content=data,
        headers={
            "Content-Disposition":
                'attachment; filename="audaxity-my-data.json"',
        },
    )


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_my_account(
    body: AccountDeletion,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Erase this account and everything personal to it. Cannot be undone.

    Refuses, naming them, while the account still owns courses: deleting it then
    would take lectures and notes away from the students studying them. 409 with
    a sentence saying what to do, rather than a cascade nobody asked for.
    """
    if not verify_password(body.password, current_user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, WRONG_PASSWORD)
    AccountDataService(db).delete(current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
