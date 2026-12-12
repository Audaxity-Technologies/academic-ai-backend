from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.core import login_throttle as throttle_module
from app.core.shared_state import MemoryWindows
from app.core.login_throttle import LoginThrottle, MAX_FAILURES_PER_EMAIL, WINDOW_SECONDS
from app.core.security import hash_password
from app.schemas.auth import LoginRequest
from app.services import auth_service


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_an_email_is_locked_after_repeated_failures_and_unlocks_after_the_window():
    clock = Clock()
    throttle = LoginThrottle(MemoryWindows(clock))
    for _ in range(MAX_FAILURES_PER_EMAIL):
        assert throttle.retry_after("A@x.org", "1.1.1.1") == 0
        throttle.failed("a@x.org", "1.1.1.1")
    assert throttle.retry_after("a@x.org", "2.2.2.2") == WINDOW_SECONDS
    assert throttle.retry_after("other@x.org", "2.2.2.2") == 0
    clock.now += WINDOW_SECONDS
    assert throttle.retry_after("a@x.org", "2.2.2.2") == 0


def test_one_address_guessing_many_emails_is_limited():
    throttle = LoginThrottle(MemoryWindows(Clock()))
    for index in range(throttle_module.MAX_FAILURES_PER_ADDRESS):
        throttle.failed(f"user{index}@x.org", "9.9.9.9")
    assert throttle.retry_after("fresh@x.org", "9.9.9.9") > 0
    assert throttle.retry_after("fresh@x.org", "8.8.8.8") == 0


def test_success_clears_the_email_count():
    throttle = LoginThrottle(MemoryWindows(Clock()))
    for _ in range(MAX_FAILURES_PER_EMAIL - 1):
        throttle.failed("a@x.org", None)
    throttle.succeeded("a@x.org")
    throttle.failed("a@x.org", None)
    assert throttle.retry_after("a@x.org", None) == 0


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr(auth_service, "login_throttle", LoginThrottle(MemoryWindows(Clock())))
    user = SimpleNamespace(id="u1", password_hash=hash_password("right-password-1"), is_active=True)
    instance = auth_service.AuthService(Mock())
    instance.user_repository = Mock()
    instance.user_repository.get_by_email.side_effect = (
        lambda email: user if email == "teacher@x.org" else None)
    return instance


def _login(service, email, password):
    return service.login(LoginRequest(email=email, password=password), client_address="1.2.3.4")


def test_sign_in_answers_429_after_too_many_wrong_passwords(service):
    for _ in range(MAX_FAILURES_PER_EMAIL):
        with pytest.raises(HTTPException) as wrong:
            _login(service, "teacher@x.org", "wrong-password")
        assert wrong.value.status_code == 401
    with pytest.raises(HTTPException) as locked:
        _login(service, "teacher@x.org", "right-password-1")
    assert locked.value.status_code == 429
    assert "Too many sign-in attempts" in locked.value.detail
    assert int(locked.value.headers["Retry-After"]) > 0


def test_unknown_emails_fail_the_same_way_and_count(service):
    with pytest.raises(HTTPException) as unknown:
        _login(service, "nobody@x.org", "whatever-pass")
    assert unknown.value.status_code == 401
    assert unknown.value.detail == "Invalid email or password"


def test_the_right_password_still_signs_in(service):
    assert _login(service, "teacher@x.org", "right-password-1").access_token
