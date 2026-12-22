"""Small, process-local and persistent rate/token limits for AgentReady."""

import hashlib
import os
from collections import deque
from datetime import UTC, datetime
from math import ceil
from threading import Lock
from time import monotonic
from typing import Any, Protocol

from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY = 8192


def hash_client_key(raw: str) -> str:
    """Hash a client address with a process-local salt so IPs are never stored raw."""
    salt = os.environ.get("CLIENT_HASH_SALT", "agentready-local")
    return hashlib.sha256(f"{salt}:{raw}".encode()).hexdigest()[:16]


def utc_day() -> str:
    """Return the current UTC date key (YYYY-MM-DD)."""
    return datetime.now(UTC).strftime("%Y-%m-%d")


class Budget:
    """A rolling window, shared by one operator across all client addresses."""

    def __init__(self, maximum: int) -> None:
        self.timestamps: deque[float] = deque()
        self.maximum = maximum

    def retry_after(self) -> int:
        """Reserve a request or return seconds until the oldest slot expires."""
        # No await between checking and reserving a slot on this event loop.
        now = monotonic()
        while self.timestamps and self.timestamps[0] <= now - 60:
            self.timestamps.popleft()
        if len(self.timestamps) >= self.maximum:
            return max(1, ceil(self.timestamps[0] + 60 - now))
        self.timestamps.append(now)
        return 0


class KeyedBudget:
    """Bounded per-client rolling-window limiter keyed by hashed client identifier."""

    def __init__(self, maximum: int, *, max_keys: int = 512) -> None:
        self.maximum = maximum
        self.max_keys = max(1, max_keys)
        self._buckets: dict[str, Budget] = {}

    def retry_after(self, client_key: str) -> int:
        """Check and reserve one slot for the given hashed client key."""
        if client_key not in self._buckets:
            if len(self._buckets) >= self.max_keys:
                del self._buckets[next(iter(self._buckets))]
            self._buckets[client_key] = Budget(self.maximum)
        return self._buckets[client_key].retry_after()


class DailyTokenBudget(Protocol):
    """Abstract persistent UTC daily token spend ceiling."""

    limit: int

    def check(self, projected_tokens: int = 0) -> bool:
        """Return True when the daily budget can accommodate projected_tokens."""
        ...

    def record(self, tokens: int) -> int:
        """Add consumed tokens to today's UTC bucket and return the new total."""
        ...

    def used(self) -> int:
        """Return tokens consumed today (UTC)."""
        ...


class InMemoryDailyBudget:
    """Process-local UTC daily token counter (default for CLI, tests and stateless mode)."""

    def __init__(self, limit: int) -> None:
        self.limit = max(0, limit)
        self._lock = Lock()
        self._day = utc_day()
        self._tokens = 0

    def _roll(self) -> None:
        today = utc_day()
        if today != self._day:
            self._day = today
            self._tokens = 0

    def used(self) -> int:
        with self._lock:
            self._roll()
            return self._tokens

    def check(self, projected_tokens: int = 0) -> bool:
        if self.limit <= 0:
            return False
        with self._lock:
            self._roll()
            return (self._tokens + max(0, projected_tokens)) <= self.limit

    def record(self, tokens: int) -> int:
        with self._lock:
            self._roll()
            self._tokens += max(0, tokens)
            return self._tokens


class SQLDailyBudget:
    """Persistent UTC daily token counter backed by SQLAlchemy (Postgres or SQLite)."""

    def __init__(self, engine: Any, limit: int) -> None:
        from sqlalchemy import Column, Integer, MetaData, String, Table

        self.engine = engine
        self.limit = max(0, limit)
        meta = MetaData()
        self.table = Table(
            "daily_llm_usage",
            meta,
            Column("day", String(10), primary_key=True),
            Column("tokens", Integer, nullable=False, default=0),
        )
        meta.create_all(engine, checkfirst=True)

    def used(self) -> int:
        from sqlalchemy import select

        day = utc_day()
        with self.engine.connect() as conn:
            row = conn.execute(
                select(self.table.c.tokens).where(self.table.c.day == day)
            ).scalar_one_or_none()
            return int(row or 0)

    def check(self, projected_tokens: int = 0) -> bool:
        if self.limit <= 0:
            return False
        return (self.used() + max(0, projected_tokens)) <= self.limit

    def record(self, tokens: int) -> int:
        from sqlalchemy import insert, select, update

        amount = max(0, tokens)
        day = utc_day()
        with self.engine.begin() as conn:
            current = conn.execute(
                select(self.table.c.tokens).where(self.table.c.day == day)
            ).scalar_one_or_none()
            if current is None:
                conn.execute(insert(self.table).values(day=day, tokens=amount))
                return amount
            new_total = int(current) + amount
            conn.execute(
                update(self.table)
                .where(self.table.c.day == day)
                .values(tokens=new_total)
            )
            return new_total


class RedisDailyBudget:
    """Persistent UTC daily token counter backed by a Redis-like client."""

    def __init__(
        self, client: Any, limit: int, *, prefix: str = "agentready:llm"
    ) -> None:
        self.client = client
        self.limit = max(0, limit)
        self.prefix = prefix

    def _key(self) -> str:
        return f"{self.prefix}:{utc_day()}"

    def used(self) -> int:
        value = self.client.get(self._key())
        return int(value) if value is not None else 0

    def check(self, projected_tokens: int = 0) -> bool:
        if self.limit <= 0:
            return False
        return (self.used() + max(0, projected_tokens)) <= self.limit

    def record(self, tokens: int) -> int:
        key = self._key()
        total = int(self.client.incrby(key, max(0, tokens)))
        self.client.expire(key, 172_800)
        return total


def require_single_worker(shared_store_configured: bool) -> None:
    """Fail fast when multi-worker serving is requested without shared Redis state."""
    raw = os.environ.get("WEB_CONCURRENCY", "1").strip()
    try:
        workers = int(raw) if raw else 1
    except ValueError:
        workers = 1
    if workers > 1 and not shared_store_configured:
        raise RuntimeError(
            "WEB_CONCURRENCY > 1 requires REDIS_URL for shared rate limits and budgets."
        )


class BodyLimit:
    """Count actual chunks before FastAPI buffers or parses the request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        size = 0

        async def limited() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_BODY:
                raise HTTPException(413, "Request too large.")
            return message

        await self.app(scope, limited if scope["type"] == "http" else receive, send)
