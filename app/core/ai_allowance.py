"""A per-person allowance on requests that spend AI capacity.

Every tutor answer, generated deck of flashcards, practice exam, explanation,
transcription and spoken reply costs provider tokens or minutes of CPU, and all
users of a deployment share one provider budget. Without a limit, one script, or
one student holding down Enter, could spend the day's budget and take every AI
feature away from everyone else.

The allowance is generous for real use (AI_REQUESTS_PER_WINDOW, default 40 every
10 minutes per person) and answers 429 with Retry-After beyond it.

Where the counting happens is `app.core.shared_state`: this process's memory
without `REDIS_URL`, and Redis with it. That is the difference between an
allowance and an allowance *per API worker* — before, running two workers
silently doubled it.
"""
from __future__ import annotations

import math

from fastapi import Depends, HTTPException, status

from app.core import shared_state
from app.core.config import settings
from app.database.dependencies.auth import get_current_user
from app.models.user import User


class SlidingWindow:
    """One named allowance, counted wherever shared state lives."""

    def __init__(self, limit: int, window_seconds: float, windows=None,
                 prefix: str = "ai:"):
        self.limit = limit
        self.window = window_seconds
        self._windows = windows
        self._prefix = prefix

    @property
    def windows(self):
        """Where the counting happens.

        Injectable so a test can drive a clock it owns; otherwise read at call
        time, not import time, so the module stays pointable at Redis.
        """
        return self._windows if self._windows is not None else shared_state.windows

    def take(self, key: str) -> int:
        """Count one request. Returns 0 if allowed, else seconds until one is."""
        return self.windows.take(self._prefix + key, self.limit, self.window)

    def clear(self) -> None:
        self.windows.clear()


ai_window = SlidingWindow(settings.AI_REQUESTS_PER_WINDOW,
                          settings.AI_WINDOW_MINUTES * 60)


def spend_ai_allowance(current_user: User = Depends(get_current_user)) -> None:
    """Route dependency: refuse an AI request beyond the person's allowance."""
    wait = ai_window.take(str(current_user.id))
    if wait:
        minutes = max(1, math.ceil(wait / 60))
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "You have made a lot of AI requests in a short time. Try again in "
            f"{minutes} minute{'s' if minutes != 1 else ''}.",
            headers={"Retry-After": str(wait)},
        )
