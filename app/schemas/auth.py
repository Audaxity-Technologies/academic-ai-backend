from pydantic import BaseModel, EmailStr, Field

from app.schemas.user import PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class MeResponse(BaseModel):
    id: str
    email: EmailStr
    full_name: str
    role: str

class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetCheck(BaseModel):
    token: str = Field(min_length=1, max_length=2000)


class PasswordResetConfirm(PasswordResetCheck):
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH,
                              max_length=PASSWORD_MAX_LENGTH)
