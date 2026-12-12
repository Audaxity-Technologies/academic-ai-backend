"""The state several processes have to agree about.

Three small things in this system are counted or claimed rather than stored:
how many sign-in attempts an address has made, how much AI capacity a person has
spent, and which lectures are already being processed. All three were per-process
dictionaries, and that single fact is why the API could not be run with more than
one worker: two processes would grant two allowances, accept two sign-in budgets
and each hold their own idea of what was in flight.

This module gives each of them one interface and two implementations. Without
`REDIS_URL` the behaviour is exactly what it was — in-memory, correct for one
process, which is a laptop and a small single-server installation. With it, the
same operations run in Redis and are shared, which is what makes a second API
worker safe.

Both implementations are exercised by the tests; the Redis one against a fake
server, so the Lua below is executed rather than merely written.
"""
from __future__ import annotations

import logging
import math
import threading
import time
import uuid
from collections import deque
from typing import Protocol

from app.core.config import settings

logger = logging.getLogger(__name__)


class Windows(Protocol):
    """A set of named sliding windows: count a hit, or learn how long to wait."""

    def take(self, key: str, limit: int, window_seconds: float) -> int: ...
    def add(self, key: str, window_seconds: float) -> None: ...
    def count(self, key: str, window_seconds: float) -> int: ...
    def oldest_age(self, key: str, window_seconds: float) -> float | None: ...
    def forget(self, key: str) -> None: ...
    def clear(self) -> None: ...


class MemoryWindows:
    """One process's own counts. What this project did before, unchanged."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def _recent(self, key: str, now: float, window: float) -> deque[float]:
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= window:
            hits.popleft()
        return hits

    def take(self, key: str, limit: int, window_seconds: float) -> int:
        now = self._clock()
        with self._lock:
            hits = self._recent(key, now, window_seconds)
            if len(hits) >= limit:
                return max(1, math.ceil(window_seconds - (now - hits[0])))
            hits.append(now)
            return 0

    def add(self, key: str, window_seconds: float) -> None:
        now = self._clock()
        with self._lock:
            self._recent(key, now, window_seconds).append(now)

    def count(self, key: str, window_seconds: float) -> int:
        now = self._clock()
        with self._lock:
            return len(self._recent(key, now, window_seconds))

    def oldest_age(self, key: str, window_seconds: float) -> float | None:
        now = self._clock()
        with self._lock:
            hits = self._recent(key, now, window_seconds)
            return (now - hits[0]) if hits else None

    def forget(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()


# A sliding window in Redis is a sorted set scored by timestamp: drop what has
# left the window, count what is left, add one if there is room. All three have
# to happen without another process interleaving, so it is one Lua script rather
# than three commands — a pipeline would still race, and WATCH/retry would be
# slower and longer for no gain.
_TAKE = """
local key, now, window, limit = KEYS[1], tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local used = redis.call('ZCARD', key)
if used >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  return math.max(1, math.ceil(window - (now - tonumber(oldest[2]))))
end
redis.call('ZADD', key, now, ARGV[4])
redis.call('EXPIRE', key, math.ceil(window))
return 0
"""


class RedisWindows:
    """The same windows, shared by every process that uses this Redis."""

    def __init__(self, client, prefix: str = "aud:win:"):
        self._redis = client
        self._prefix = prefix
        self._take = client.register_script(_TAKE)

    def _key(self, key: str) -> str:
        return self._prefix + key

    def take(self, key: str, limit: int, window_seconds: float) -> int:
        return int(self._take(
            keys=[self._key(key)],
            args=[time.time(), window_seconds, limit, uuid.uuid4().hex],
        ))

    def add(self, key: str, window_seconds: float) -> None:
        now = time.time()
        full = self._key(key)
        self._redis.zadd(full, {uuid.uuid4().hex: now})
        self._redis.expire(full, math.ceil(window_seconds))

    def count(self, key: str, window_seconds: float) -> int:
        now = time.time()
        full = self._key(key)
        self._redis.zremrangebyscore(full, "-inf", now - window_seconds)
        return int(self._redis.zcard(full))

    def oldest_age(self, key: str, window_seconds: float) -> float | None:
        now = time.time()
        full = self._key(key)
        self._redis.zremrangebyscore(full, "-inf", now - window_seconds)
        oldest = self._redis.zrange(full, 0, 0, withscores=True)
        return (now - float(oldest[0][1])) if oldest else None

    def forget(self, key: str) -> None:
        self._redis.delete(self._key(key))

    def clear(self) -> None:
        for key in self._redis.scan_iter(self._prefix + "*"):
            self._redis.delete(key)


class Claims(Protocol):
    """Exclusive claims with a deadline, so a crash cannot hold one forever."""

    def hold(self, key: str, seconds: int) -> bool: ...
    def release(self, key: str) -> None: ...
    def clear(self) -> None: ...


class MemoryClaims:
    def __init__(self):
        self._lock = threading.Lock()
        self._held: set[str] = set()

    def hold(self, key: str, seconds: int) -> bool:
        with self._lock:
            if key in self._held:
                return False
            self._held.add(key)
            return True

    def release(self, key: str) -> None:
        with self._lock:
            self._held.discard(key)

    def clear(self) -> None:
        with self._lock:
            self._held.clear()


class RedisClaims:
    """SET NX with an expiry.

    The expiry is what makes this safe across a crash. An in-memory claim dies
    with the process that held it, which is accidentally correct; a claim in
    Redis would outlive it and refuse that lecture forever, so every claim is
    given a deadline longer than any run could legitimately take.
    """

    def __init__(self, client, prefix: str = "aud:claim:"):
        self._redis = client
        self._prefix = prefix

    def hold(self, key: str, seconds: int) -> bool:
        return bool(self._redis.set(self._prefix + key, "1", nx=True, ex=seconds))

    def release(self, key: str) -> None:
        self._redis.delete(self._prefix + key)

    def clear(self) -> None:
        for key in self._redis.scan_iter(self._prefix + "*"):
            self._redis.delete(key)


_client = None
_resolved = False


def redis_client():
    """The shared Redis, or None when this deployment is single-process.

    Resolved once. A `REDIS_URL` that is set but unreachable is a configuration
    error worth failing loudly for at start-up rather than silently degrading to
    per-process state, which would look like it worked and quietly double every
    allowance.
    """
    global _client, _resolved
    if _resolved:
        return _client
    _resolved = True
    if not settings.REDIS_URL:
        return None
    import redis  # imported here so a single-process install need not have it

    # Bytes, not strings. RQ stores each job as a pickle, and a client built
    # with `decode_responses=True` tries to read that pickle as UTF-8 and raises
    # — the queue simply does not work on a decoding client. Nothing this module
    # stores needs decoding: the windows hold numbers, the claims hold a marker.
    client = redis.Redis.from_url(settings.REDIS_URL)
    client.ping()
    logger.info("Shared state is in Redis; several API processes are safe")
    _client = client
    return _client


def _build():
    client = redis_client()
    if client is None:
        return MemoryWindows(), MemoryClaims()
    return RedisWindows(client), RedisClaims(client)


windows, claims = _build()


def reset_for_tests(new_windows: Windows, new_claims: Claims) -> None:
    """Point this module at a different pair. Used by the tests, nowhere else."""
    global windows, claims
    windows, claims = new_windows, new_claims
