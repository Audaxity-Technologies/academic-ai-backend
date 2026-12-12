"""An open page renews its token, within a cap from when the password was typed."""
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.api.v1.auth import router as auth
from app.core.config import settings
from app.core.security import create_access_token, decode_access_token, password_stamp


def _person(active=True):
    return SimpleNamespace(id=uuid4(), password_hash="stored-hash", is_active=active)


def _bearer(token):
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def test_a_valid_token_is_renewed_with_the_same_sign_in_time_and_password_stamp():
    person = _person()
    signed_in = int(time.time()) - 3600
    old = create_access_token(str(person.id), person.password_hash, auth_time=signed_in)
    fresh = decode_access_token(auth.refresh(_bearer(old), person).access_token)
    assert fresh["sub"] == str(person.id)
    assert fresh["auth_time"] == signed_in
    assert fresh["pwd"] == password_stamp(person.password_hash)
    assert fresh["exp"] > decode_access_token(old)["exp"] - 1


def test_renewal_stops_after_the_session_cap():
    person = _person()
    long_ago = int(time.time()) - settings.SESSION_MAX_HOURS * 3600 - 60
    old = create_access_token(str(person.id), person.password_hash, auth_time=long_ago)
    with pytest.raises(HTTPException) as refused:
        auth.refresh(_bearer(old), person)
    assert refused.value.status_code == 401


def test_an_inactive_account_is_not_renewed():
    person = _person(active=False)
    token = create_access_token(str(person.id), person.password_hash)
    with pytest.raises(HTTPException) as refused:
        auth.refresh(_bearer(token), person)
    assert refused.value.status_code == 403


def test_a_token_from_before_auth_time_existed_is_still_renewed():
    import jwt
    person = _person()
    legacy = jwt.encode({"sub": str(person.id), "exp": int(time.time()) + 600,
                         "pwd": password_stamp(person.password_hash)},
                        settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    assert auth.refresh(_bearer(legacy), person).access_token
