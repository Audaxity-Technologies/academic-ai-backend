"""Slow down password guessing at sign-in.

Failed sign-ins are counted per email address and per client address over a
sliding window. Once either passes its limit, sign-in for that email or address
answers 429 with Retry-After until the oldest failure leaves the window. A
successful sign-in clears the email's count.

Counts live in this process's memory: enough for a single server process, and
lost on restart. Running several workers or servers multiplies the allowance by
their number; a shared store (Redis) is the next step for that deployment.
Behind a reverse proxy, start uvicorn with --proxy-headers and
--forwarded-allow-ips set to the proxy, or every request appears to come from
the proxy and one attacker can lock everyone out of the per-address allowance.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque

WINDOW_SECONDS = 15 * 60
MAX_FAILURES_PER_EMAIL = 5
MAX_FAILURES_PER_ADDRESS = 30


class LoginThrottle:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = {}

    def _recent(self, key: str, now: float) -> deque[float]:
        times = self._failures.get(key)
        if times is None:
            return deque()
        while times and now - times[0] >= WINDOW_SECONDS:
            times.popleft()
        if not times:
            self._failures.pop(key, None)
        return times

    def retry_after(self, email: str, address: str | None) -> int:
        """Seconds until this sign-in may be tried, or 0 if it may be tried now."""
        now = self._clock()
        wait = 0.0
        with self._lock:
            for key, limit in self._keys(email, address):
                times = self._recent(key, now)
                if len(times) >= limit:
                    wait = max(wait, WINDOW_SECONDS - (now - times[0]))
        return math.ceil(wait) if wait > 0 else 0

    def failed(self, email: str, address: str | None) -> None:
        now = self._clock()
        with self._lock:
            for key, _ in self._keys(email, address):
                self._recent(key, now)
                self._failures.setdefault(key, deque()).append(now)

    def succeeded(self, email: str) -> None:
        with self._lock:
            self._failures.pop(self._email_key(email), None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()

    @staticmethod
    def _email_key(email: str) -> str:
        return "email:" + email.strip().lower()

    def _keys(self, email: str, address: str | None):
        yield self._email_key(email), MAX_FAILURES_PER_EMAIL
        if address:
            yield "address:" + address, MAX_FAILURES_PER_ADDRESS


login_throttle = LoginThrottle()
