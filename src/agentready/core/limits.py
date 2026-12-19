"""Small, process-local limits for the single-operator API."""

from collections import deque
from math import ceil
from time import monotonic

from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY = 8192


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
