import hashlib
import hmac
from datetime import datetime, timedelta, timezone

import jwt

from app.core.config import settings
from pwdlib import PasswordHash


password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    """Hash a plaintext password."""

    return password_hash.hash(password)


def verify_password(password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against its hash."""

    return password_hash.verify(password, hashed_password)

def password_stamp(stored_hash: str) -> str:
    """A short keyed fingerprint of a user's stored password hash.

    Each token carries it. Changing the password changes the stored hash, so every
    token issued before the change stops authenticating: changing a password ends
    the other sessions. Keyed with the signing secret, so the token (which anyone
    holding it can read) reveals nothing about the hash.
    """
    return hmac.new(settings.JWT_SECRET_KEY.encode(), stored_hash.encode(),
                    hashlib.sha256).hexdigest()[:16]


def create_access_token(subject: str, stored_hash: str | None = None) -> str:
    """Create a JWT access token, stamped with the password it was issued under."""

    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
    )

    payload = {
        "sub": subject,
        "exp": expire,
    }
    if stored_hash:
        payload["pwd"] = password_stamp(stored_hash)

    return jwt.encode(
        payload,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )


def decode_access_token(token: str) -> dict:
    """Decode and validate a JWT access token."""

    return jwt.decode(
        token,
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
    )