"""Bounded TTL + LRU response cache for repeatable Gemini calls."""

import hashlib
import json
from collections import OrderedDict
from threading import Lock
from time import monotonic
from typing import Any


def build_cache_key(
    *,
    model: str,
    system_instruction: str,
    payload: Any,
    schema_name: str | None = None,
    temperature: float = 0.0,
) -> str:
    """Build a deterministic SHA-256 cache key without storing credentials."""
    canonical = json.dumps(
        {
            "model": model,
            "system": system_instruction,
            "payload": payload,
            "schema": schema_name or "",
            "temperature": round(temperature, 4),
        },
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ResponseCache:
    """Process-local, bounded cache with monotonic TTL expiration."""

    def __init__(self, *, max_entries: int = 256, ttl_seconds: int = 300) -> None:
        self.max_entries = max(0, max_entries)
        self.ttl_seconds = max(0, ttl_seconds)
        self._entries: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._lock = Lock()

    def get(self, key: str) -> str | None:
        """Return a cached response when present and unexpired."""
        if not self.max_entries or not self.ttl_seconds:
            return None
        now = monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at <= now:
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return value

    def set(self, key: str, value: str) -> None:
        """Store a response and evict the oldest entry when full."""
        if not self.max_entries or not self.ttl_seconds:
            return
        expires_at = monotonic() + self.ttl_seconds
        with self._lock:
            self._entries[key] = (expires_at, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        """Clear all cached entries."""
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
