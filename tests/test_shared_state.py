"""The state several processes have to agree about.

The property these tests exist for is the one that could not be true before:
two processes sharing one Redis grant **one** allowance between them, not one
each. Everything else here is the groundwork for that claim — including running
the Lua in `shared_state` against a real Redis protocol implementation rather
than trusting that it parses.
"""
import os
import time
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

if os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1":
    os.environ.setdefault("DATABASE_URL",
                          "postgresql+psycopg://test:test@localhost/audaxity_test_unused")
os.environ["JWT_SECRET_KEY"] = "audaxity-test-only-not-a-real-secret"

import fakeredis
import pytest

from app.core.shared_state import (
    MemoryClaims, MemoryWindows, RedisClaims, RedisWindows,
)


@pytest.fixture
def server():
    """One Redis, which several `RedisWindows` can be pointed at."""
    return fakeredis.FakeServer()


def _client(server):
    # Bytes, as production uses: RQ cannot run on a decoding client.
    return fakeredis.FakeStrictRedis(server=server)


@pytest.fixture(params=["memory", "redis"])
def pair(request, server):
    """The same tests against both implementations: they must behave alike."""
    if request.param == "memory":
        return MemoryWindows(clock=time.monotonic), MemoryClaims()
    client = _client(server)
    return RedisWindows(client), RedisClaims(client)


def test_a_window_allows_its_limit_and_then_says_how_long_to_wait(pair):
    windows, _ = pair
    key = uuid4().hex
    assert windows.take(key, 3, 60) == 0
    assert windows.take(key, 3, 60) == 0
    assert windows.take(key, 3, 60) == 0
    wait = windows.take(key, 3, 60)
    assert 0 < wait <= 60


def test_counting_and_forgetting(pair):
    windows, _ = pair
    key = uuid4().hex
    windows.add(key, 60)
    windows.add(key, 60)
    assert windows.count(key, 60) == 2
    assert windows.oldest_age(key, 60) is not None
    windows.forget(key)
    assert windows.count(key, 60) == 0
    assert windows.oldest_age(key, 60) is None


def test_hits_outside_the_window_stop_counting(pair):
    windows, _ = pair
    key = uuid4().hex
    windows.add(key, 60)
    # A window of zero length means every hit is already behind it.
    assert windows.count(key, 0) == 0


def test_a_claim_is_exclusive_until_it_is_released(pair):
    _, claims = pair
    key = uuid4().hex
    assert claims.hold(key, 60) is True
    assert claims.hold(key, 60) is False
    claims.release(key)
    assert claims.hold(key, 60) is True


# -- the point of the whole exercise ---------------------------------------


def test_two_processes_share_one_allowance(server):
    """The defect this module exists to fix.

    Two API workers each held their own counts, so a limit of three was really a
    limit of three *per worker*: the allowance silently multiplied by however
    many processes were running, which is the opposite of what a limit is for.
    """
    first = RedisWindows(_client(server))
    second = RedisWindows(_client(server))
    key = uuid4().hex

    assert first.take(key, 3, 60) == 0
    assert second.take(key, 3, 60) == 0
    assert first.take(key, 3, 60) == 0
    # The fourth attempt is refused whichever process makes it.
    assert second.take(key, 3, 60) > 0
    assert first.take(key, 3, 60) > 0


def test_two_processes_cannot_both_claim_one_lecture(server):
    """The same defect for in-flight work: a double submission to two workers."""
    first = RedisClaims(_client(server))
    second = RedisClaims(_client(server))
    key = uuid4().hex

    assert first.hold(key, 600) is True
    assert second.hold(key, 600) is False


def test_a_claim_expires_so_a_dead_process_does_not_hold_it_forever(server):
    """An in-memory claim dies with its process; a Redis one would not."""
    claims = RedisClaims(_client(server))
    key = uuid4().hex
    assert claims.hold(key, 1) is True
    time.sleep(1.2)
    assert claims.hold(key, 1) is True


# -- the queue --------------------------------------------------------------


def test_a_lecture_is_queued_when_a_queue_is_configured(server, monkeypatch):
    from app.services import job_queue

    client = _client(server)
    monkeypatch.setattr(job_queue.shared_state, "redis_client", lambda: client)
    background = Mock()
    lecture_id = uuid4()

    where = job_queue.enqueue_lecture(background, lecture_id, ("course", "digest"))

    assert where == "queue"
    background.add_task.assert_not_called()
    queue = job_queue.lecture_queue()
    assert queue.count == 1
    job = queue.jobs[0]
    assert job.args[0] == lecture_id


def test_without_a_queue_the_work_runs_in_the_api_process(monkeypatch):
    """The single-process mode, which must keep working exactly as before."""
    from app.services import job_queue

    monkeypatch.setattr(job_queue.shared_state, "redis_client", lambda: None)
    background = Mock()

    where = job_queue.enqueue_lecture(background, uuid4(), None)

    assert where == "in-process"
    background.add_task.assert_called_once()


def test_a_queue_that_cannot_be_reached_does_not_lose_the_lecture(monkeypatch):
    """A teacher's lecture matters more than the tidiness of the architecture."""
    from app.services import job_queue

    def unreachable():
        raise ConnectionError("redis is down")

    monkeypatch.setattr(job_queue.shared_state, "redis_client", unreachable)
    background = Mock()

    where = job_queue.enqueue_lecture(background, uuid4(), None)

    assert where == "in-process"
    background.add_task.assert_called_once()
