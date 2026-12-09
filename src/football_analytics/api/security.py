"""Admin access guards and lightweight per-IP rate limiting for public Beta launches."""

from __future__ import annotations

import hmac
import math
import os
import threading
import time
from collections import deque
from contextvars import ContextVar

from fastapi import HTTPException, Request

current_client_ip: ContextVar[str] = ContextVar("current_client_ip", default="local")


def extract_client_ip(request: Request) -> str:
    """Resolve client IP from X-Forwarded-For (first hop) or socket peer."""
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        first_hop = forwarded.split(",")[0].strip()
        if first_hop:
            return first_hop
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def get_env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        parsed = int(raw)
        return max(minimum, parsed)
    except ValueError:
        return default


def verify_admin_access(
    *,
    internal_details_enabled: bool,
    x_admin_key: str | None = None,
    authorization: str | None = None,
    configured_admin_key: str | None = None,
) -> None:
    """Guard admin/sync endpoints via `ADMIN_API_KEY` or local dev mode.

    - When `ADMIN_API_KEY` is configured: always requires a matching `X-Admin-Key`
      or `Authorization: Bearer <key>` header (ideal for cron jobs in production).
    - When `ADMIN_API_KEY` is unset: allowed only when `SHOW_INTERNAL_DETAILS=true`
      (local/dev), and blocked with HTTP 403 in public mode.
    """
    expected_key = (
        configured_admin_key
        if configured_admin_key is not None
        else os.getenv("ADMIN_API_KEY", "").strip()
    )

    if expected_key:
        provided = (x_admin_key or "").strip()
        if not provided and authorization:
            auth = authorization.strip()
            if auth.lower().startswith("bearer "):
                provided = auth[7:].strip()
        if not provided or not hmac.compare_digest(provided, expected_key):
            raise HTTPException(
                status_code=403,
                detail="Admin authentication required for this endpoint.",
            )
        return

    if not internal_details_enabled:
        raise HTTPException(
            status_code=403,
            detail="Administrative endpoints are disabled in public mode.",
        )


class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-IP sliding-window rate limiter."""

    def __init__(
        self,
        *,
        max_requests: int,
        window_seconds: float = 60.0,
        max_tracked_keys: int = 4096,
    ) -> None:
        self.max_requests = max(1, max_requests)
        self.window_seconds = max(1.0, window_seconds)
        self.max_tracked_keys = max(64, max_tracked_keys)
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str, *, now: float | None = None) -> tuple[bool, int]:
        """Record a request if under budget; returns `(allowed, retry_after_seconds)`."""
        current = time.monotonic() if now is None else now
        cutoff = current - self.window_seconds

        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self.max_tracked_keys:
                    self._evict_stale(cutoff)
                bucket = deque()
                self._buckets[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self.max_requests:
                retry_after = max(1, math.ceil(self.window_seconds - (current - bucket[0])))
                return False, retry_after

            bucket.append(current)
            return True, 0

    def _evict_stale(self, cutoff: float) -> None:
        stale_keys = [
            k for k, q in self._buckets.items() if not q or q[-1] <= cutoff
        ]
        for k in stale_keys:
            self._buckets.pop(k, None)
        if len(self._buckets) >= self.max_tracked_keys:
            oldest_key = next(iter(self._buckets))
            self._buckets.pop(oldest_key, None)
