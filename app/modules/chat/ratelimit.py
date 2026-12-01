"""Runs per client IP per hour, kept in this instance's memory (REQ-001 AC-4).

Per instance on purpose: no shared store to pay for (ADR-0007). With at most 3 instances a
client can get up to 3x the limit, which the OpenAI spend cap still bounds.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

from fastapi import Request


class RateLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: float = 3600,
        clock: Callable[[], float] = time.monotonic,
        max_clients: int = 10_000,
    ) -> None:
        self.limit = limit
        self.window = window_seconds
        self._clock = clock
        self._max_clients = max_clients
        self._starts: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = self._clock()
        starts = self._starts.pop(key, deque[float]())
        while starts and now - starts[0] >= self.window:
            starts.popleft()
        allowed = len(starts) < self.limit
        if allowed:
            starts.append(now)
        if starts:
            self._starts[key] = starts  # re-inserted last: most recently seen
        while len(self._starts) > self._max_clients:
            del self._starts[next(iter(self._starts))]  # forget the least recently seen
        return allowed


def client_ip(request: Request) -> str:
    """The caller's IP. Cloud Run appends the real client address as the last X-Forwarded-For
    entry, so earlier entries (which a client can set itself) are ignored."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"
