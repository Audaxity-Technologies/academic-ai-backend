"""Slow down password guessing at sign-in.

Failed sign-ins are counted per email address and per client address over a
sliding window. Once either passes its limit, sign-in for that email or address
answers 429 with Retry-After until the oldest failure leaves the window. A
successful sign-in clears the email's count.

Where the counting happens is `app.core.shared_state`: this process's memory
without `REDIS_URL`, and Redis with it. Running several workers used to multiply
the allowance by their number, which is the opposite of what a limit is for.
Behind a reverse proxy, start uvicorn with --proxy-headers and
--forwarded-allow-ips set to the proxy, or every request appears to come from
the proxy and one attacker can lock everyone out of the per-address allowance.
"""
from __future__ import annotations

import math

from app.core import shared_state

WINDOW_SECONDS = 15 * 60
MAX_FAILURES_PER_EMAIL = 5
MAX_FAILURES_PER_ADDRESS = 30


class LoginThrottle:
    """Failed sign-ins per address and per client, over a sliding window.

    `windows` exists so a test can hand in an implementation with a clock it
    controls and watch a lock expire without waiting fifteen minutes. Left out,
    it reads whatever `shared_state` resolved — memory or Redis — at call time
    rather than at import, so pointing the module elsewhere still works.
    """

    def __init__(self, windows=None):
        self._windows = windows

    @property
    def windows(self):
        return self._windows if self._windows is not None else shared_state.windows

    def retry_after(self, email: str, address: str | None) -> int:
        """Seconds until this sign-in may be tried, or 0 if it may be tried now.

        Asking does not count as an attempt: this runs before the password is
        checked, and counting here would lock an address out by looking at it.
        """
        wait = 0.0
        for key, limit in self._keys(email, address):
            if self.windows.count(key, WINDOW_SECONDS) >= limit:
                age = self.windows.oldest_age(key, WINDOW_SECONDS)
                if age is not None:
                    wait = max(wait, WINDOW_SECONDS - age)
        return math.ceil(wait) if wait > 0 else 0

    def failed(self, email: str, address: str | None) -> None:
        for key, _ in self._keys(email, address):
            self.windows.add(key, WINDOW_SECONDS)

    def succeeded(self, email: str) -> None:
        """A correct password clears that address's count, not the client's.

        Only the email key: one person signing in correctly must not wipe the
        per-address count, or an attacker with one valid account of their own
        could reset their budget between every guess.
        """
        self.windows.forget(self._email_key(email))

    def clear(self) -> None:
        self.windows.clear()

    @staticmethod
    def _email_key(email: str) -> str:
        return "login:email:" + email.strip().lower()

    def _keys(self, email: str, address: str | None):
        yield self._email_key(email), MAX_FAILURES_PER_EMAIL
        if address:
            yield "login:address:" + address, MAX_FAILURES_PER_ADDRESS


login_throttle = LoginThrottle()
