from datetime import datetime
from uuid import UUID
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.core.constants import UserRole


class UserBase(BaseModel):
    email: EmailStr
    full_name: str


# The sign-up form asked for 8 characters, but the API accepted anything, so a
# one-letter password could be registered by calling it directly. The same rule now
# holds wherever a password is set.
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


class UserCreate(UserBase):
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    role: Literal["student", "teacher"] = "student"


class UserUpdate(BaseModel):
    full_name: str | None = None
    email: EmailStr | None = None
    is_active: bool | None = None


class UserResponse(UserBase):
    id: UUID
    role: UserRole
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ProfileUpdate(BaseModel):
    """What a person may change about their own account."""

    full_name: str = Field(min_length=1, max_length=255)


class AccountDeletion(BaseModel):
    """Deleting an account asks for the password again.

    Not security theatre: a signed-in browser left open is the ordinary way an
    account gets destroyed by someone who is not its owner, and this is the one
    action in the product that cannot be undone.
    """

    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH,
                              max_length=PASSWORD_MAX_LENGTH)
