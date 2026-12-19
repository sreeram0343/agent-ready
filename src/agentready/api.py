"""Single-operator API for bounded scans of explicitly approved origins."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from secrets import compare_digest
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from agentready import storage
from agentready.analyzer.crawler import CrawlReport, crawl
from agentready.analyzer.fetcher import Fetcher
from agentready.analyzer.scoring import Scorecard, score_page
from agentready.analyzer.validator import validate_url
from agentready.core.config import Settings, get_settings
from agentready.core.exceptions import AgentReadyError
from agentready.core.logger import configure_logging, get_logger

logger = get_logger(__name__)


class ScanRequest(BaseModel, extra="forbid"):
    url: str = Field(min_length=1, max_length=2048)
    max_pages: int | None = Field(default=None, ge=1, le=100, strict=True)


class Summary(BaseModel):
    id: UUID
    target: str
    created_at: datetime
    score: float | None


class PageResult(BaseModel):
    path: str
    score: Scorecard


class Report(BaseModel):
    site_score: float | None
    pages: list[PageResult]
    attempted: int
    failed: int
    blocked: int
    duplicates: int


class Snapshot(Summary):
    report: Report


def summarize(result: CrawlReport) -> Report:
    """Persist paths and aggregate evidence only. Omit query strings and HTML."""
    pages = [
        PageResult(path=urlsplit(p.url).path, score=score_page(p)) for p in result.pages
    ]
    total = sum(p.score.overall for p in pages)
    return Report(
        pages=pages,
        site_score=round(total / len(pages), 2) if pages else None,
        attempted=result.attempted,
        failed=result.failed,
        blocked=result.blocked,
        duplicates=result.duplicates,
    )


def origin(value: str) -> str:
    """Require the root of an approved site for comparable scans."""
    url = validate_url(value)
    if urlsplit(url).path != "/" or "?" in url or "#" in value:
        raise ValueError("Expected an origin.")
    return url


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create one connection pool per application process."""
    config = settings or get_settings()
    token = config.api_token.get_secret_value() if config.api_token else ""
    if not token.isascii() or len(token) < 32 or not token.isalnum():
        raise ValueError("Set API_TOKEN to at least 32 random alphanumeric characters.")
    approved = {
        origin(item.strip())
        for item in config.approved_origins.split(",")
        if item.strip()
    }
    engine = storage.database(config)
    busy = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="AgentReady", lifespan=lifespan)

    def authorize(authorization: str = Header(default="")) -> None:
        if not compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(
                401, "Authentication required.", headers={"WWW-Authenticate": "Bearer"}
            )

    protected = [Depends(authorize)]

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": "Invalid request."}, 422)

    @app.exception_handler(SQLAlchemyError)
    async def unavailable(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.error("Database unavailable")
        return JSONResponse({"detail": "Storage unavailable."}, 503)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        start = monotonic()
        response = await call_next(request)
        route = request.scope.get("route")
        logger.info(
            "route=%s status=%d duration_ms=%.1f",
            getattr(route, "path", "unknown"),
            response.status_code,
            1000 * (monotonic() - start),
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready() -> dict[str, str]:
        storage.ready(engine)
        return {"status": "ready"}

    @app.get("/scans", dependencies=protected)
    def history(
        limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=100000)
    ) -> list[Summary]:
        return [
            Summary.model_validate(row)
            for row in storage.history(engine, limit, offset)
        ]

    @app.get("/scans/{key}", dependencies=protected)
    def detail(key: UUID) -> Snapshot:
        row = storage.get_scan(engine, key)
        if not row:
            raise HTTPException(404, "Scan not found.")
        return Snapshot.model_validate(row)

    @app.post("/scans", dependencies=protected, status_code=201)
    async def scan(payload: ScanRequest) -> Snapshot:
        try:
            url = origin(payload.url)
        except (AgentReadyError, ValueError):
            raise HTTPException(422, "Enter a valid website origin.") from None
        if url not in approved:
            raise HTTPException(403, "Origin is not approved.")
        budget = payload.max_pages or config.max_pages
        if budget > config.max_pages:
            raise HTTPException(422, "Page limit exceeds server budget.")
        # Scans finish within the request. Reject overlap instead of growing an unbounded queue.
        if busy.locked():
            raise HTTPException(429, "Scan already running.")
        async with busy:
            try:
                async with (
                    asyncio.timeout(90),
                    Fetcher(config.model_copy(update={"max_pages": budget})) as client,
                ):
                    report = summarize(await crawl(url, client))
            except TimeoutError:
                raise HTTPException(504, "Scan timed out.") from None
            except AgentReadyError:
                raise HTTPException(502, "Unable to verify website policy.") from None
            # Keep blocking database work off the event loop and outside network I/O.
            key = await asyncio.to_thread(
                storage.save_scan, engine, url, report.model_dump(mode="json")
            )
            return await asyncio.to_thread(detail, key)

    return app
