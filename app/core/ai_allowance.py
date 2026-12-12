"""A per-person allowance on requests that spend AI capacity.

Every tutor answer, generated deck of flashcards, practice exam, explanation,
transcription and spoken reply costs provider tokens or minutes of CPU, and all
users of a deployment share one provider budget. Without a limit, one script, or
one student holding down Enter, could spend the day's budget and take every AI
feature away from everyone else.

The allowance is generous for real use (AI_REQUESTS_PER_WINDOW, default 40 every
10 minutes per person) and answers 429 with Retry-After beyond it. Counts live in
this process's memory, like the sign-in limit (see DEPLOYMENT.md, Known limits).
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque

from fastapi import Depends, HTTPException, status

from app.core.config import settings
from app.database.dependencies.auth import get_current_user
from app.models.user import User


class SlidingWindow:
    def __init__(self, limit: int, window_seconds: float, clock=time.monotonic):
        self.limit = limit
        self.window = window_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def take(self, key: str) -> int:
        """Count one request. Returns 0 if allowed, else seconds until one is."""
        now = self._clock()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(1, math.ceil(self.window - (now - hits[0])))
            hits.append(now)
            return 0

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()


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
