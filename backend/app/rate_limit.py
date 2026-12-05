"""Per-user sliding-window rate limiter for uploads and AI calls."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from uuid import UUID

from fastapi import HTTPException, status


class SlidingWindowRateLimiter:
    """In-memory per-user sliding window rate limiter."""

    def __init__(self) -> None:
        self._buckets: dict[tuple[UUID, str], deque[float]] = defaultdict(deque)

    def check_and_record(
        self,
        user_id: UUID,
        action: str,
        limit: int,
        window_seconds: int = 3600,
    ) -> None:
        """Raise 429 if the user exceeded `limit` calls for `action` in `window_seconds`."""
        now = time.monotonic()
        cutoff = now - window_seconds
        bucket = self._buckets[(user_id, action)]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="You've reached the hourly limit. Please wait a little while and try again.",
            )
        bucket.append(now)

    def reset(self) -> None:
        """Clear all recorded buckets (used in tests)."""
        self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()
