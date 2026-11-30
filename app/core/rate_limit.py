import threading
import time
from collections import defaultdict, deque

from fastapi import Request

from app.core.config import settings
from app.core.exceptions import RateLimitExceededError


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by scope and client IP."""

    def __init__(self, *, window_seconds: int = 60) -> None:
        self.window_seconds = window_seconds
        self._buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, *, scope: str, client_key: str, max_requests: int) -> None:
        """Record a request timestamp or raise RateLimitExceededError when quota is exceeded."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        bucket_key = (scope, client_key)

        with self._lock:
            bucket = self._buckets[bucket_key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= max_requests:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])) + 1)
                raise RateLimitExceededError(
                    f"Rate limit exceeded for {scope}. Try again in {retry_after}s.",
                    retry_after=retry_after,
                )

            bucket.append(now)

    def reset(self) -> None:
        """Clear all recorded rate-limit buckets (primarily for isolated tests)."""
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter(window_seconds=60)


def rate_limit_dependency(scope: str, *, max_requests: int | None = None):
    """Build a FastAPI dependency enforcing per-IP sliding-window rate limits."""

    def _check_limit(request: Request) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return

        limit = max_requests
        if limit is None:
            if scope == "auth_login":
                limit = settings.RATE_LIMIT_LOGIN_PER_MINUTE
            else:
                limit = settings.RATE_LIMIT_EXTERNAL_PER_MINUTE

        forwarded_for = request.headers.get("X-Forwarded-For")
        client_ip = (
            forwarded_for.split(",")[0].strip()
            if forwarded_for
            else (request.client.host if request.client else "unknown")
        )
        rate_limiter.check(scope=scope, client_key=client_ip, max_requests=limit)

    return _check_limit
