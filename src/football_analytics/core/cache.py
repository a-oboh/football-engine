"""Thread-safe bounded LRU and TTL in-memory caches."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict


class BoundedLRUCache[K, V]:
    """Thread-safe bounded least-recently-used in-memory cache."""

    def __init__(self, max_size: int = 64) -> None:
        self._max_size = max(1, max_size)
        self._lock = threading.Lock()
        self._data: OrderedDict[K, V] = OrderedDict()

    def get(self, key: K) -> V | None:
        with self._lock:
            value = self._data.get(key)
            if value is not None:
                self._data.move_to_end(key)
            return value

    def set(self, key: K, value: V) -> None:
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self._max_size:
                self._data.popitem(last=False)

    def delete(self, key: K) -> None:
        with self._lock:
            self._data.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)


class TTLCache[K, V]:
    """Thread-safe time-to-live cache backed by monotonic time."""

    def __init__(self, ttl_seconds: float = 60.0) -> None:
        self._ttl_seconds = max(0.1, ttl_seconds)
        self._lock = threading.Lock()
        self._entries: dict[K, tuple[float, V]] = {}

    def get(self, key: K, *, now: float | None = None) -> tuple[bool, V | None]:
        """Return `(hit, value)` so cached `None` values stay distinct from misses."""
        current = time.monotonic() if now is None else now
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return False, None
            expires_at, value = entry
            if current >= expires_at:
                self._entries.pop(key, None)
                return False, None
            return True, value

    def set(
        self,
        key: K,
        value: V,
        *,
        ttl_seconds: float | None = None,
        now: float | None = None,
    ) -> None:
        current = time.monotonic() if now is None else now
        ttl = self._ttl_seconds if ttl_seconds is None else max(0.1, ttl_seconds)
        with self._lock:
            self._entries[key] = (current + ttl, value)

    def invalidate(self, key: K) -> None:
        with self._lock:
            self._entries.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
