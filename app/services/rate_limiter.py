"""Small in-memory sliding-window rate limiter (per user or conversation)."""

import time
from collections import deque


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: int):
        super().__init__("rate limit exceeded")
        self.retry_after = retry_after


class SlidingWindowRateLimiter:
    def __init__(self, limit: int, window_seconds: int, clock=time.monotonic):
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> None:
        now = self._clock()
        hits = self._hits.setdefault(key, deque())

        while hits and now - hits[0] >= self._window:
            hits.popleft()

        if len(hits) >= self._limit:
            raise RateLimitExceeded(retry_after=max(1, int(self._window - (now - hits[0]))))

        hits.append(now)

        if len(self._hits) > 50000:  # opportunistic cleanup
            for k in [k for k, v in self._hits.items() if not v or now - v[-1] >= self._window]:
                self._hits.pop(k, None)
