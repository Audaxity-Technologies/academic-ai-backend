"""One person cannot spend everyone's AI capacity."""
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core import ai_allowance
from app.core.ai_allowance import SlidingWindow
from app.core.shared_state import MemoryWindows
from app.database.dependencies.auth import get_current_user
from app.main import app


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_the_window_allows_the_limit_then_waits():
    clock = Clock()
    window = SlidingWindow(3, 600, MemoryWindows(clock))
    assert [window.take("a") for _ in range(3)] == [0, 0, 0]
    assert window.take("a") == 600
    assert window.take("b") == 0
    clock.now = 300
    assert window.take("a") == 300
    clock.now = 600
    assert window.take("a") == 0


def test_an_ai_route_answers_429_beyond_the_allowance(monkeypatch):
    monkeypatch.setattr(ai_allowance, "ai_window", SlidingWindow(2, 600))
    person = SimpleNamespace(id=uuid4(), role="student", is_active=True)
    app.dependency_overrides[get_current_user] = lambda: person
    try:
        client = TestClient(app)
        # An empty upload is refused (422) but still counts as a request.
        codes = [client.post("/api/v1/tutor/transcribe").status_code for _ in range(3)]
        assert codes[:2] != [429, 429]
        assert codes[2] == 429
        refused = client.post("/api/v1/tutor/transcribe")
        assert refused.status_code == 429
        assert "Try again in" in refused.json()["detail"]
        assert int(refused.headers["Retry-After"]) > 0
    finally:
        app.dependency_overrides.pop(get_current_user, None)
