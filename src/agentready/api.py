"""Single-operator API for bounded scans of explicitly approved origins."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from secrets import compare_digest
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from agentready import storage
from agentready.analyzer.crawler import CrawlReport, Outcome, crawl
from agentready.analyzer.fetcher import Fetcher
from agentready.analyzer.scoring import Scorecard, score_page
from agentready.analyzer.sitemap import SitemapStats
from agentready.analyzer.validator import validate_url
from agentready.core.config import Settings, get_settings
from agentready.core.exceptions import AgentReadyError
from agentready.core.ledger import Ledger
from agentready.core.limits import (
    MAX_BODY,
    BodyLimit,
    Budget,
    KeyedBudget,
    hash_client_key,
    require_single_worker,
)
from agentready.core.logger import configure_logging, get_logger
from agentready.evaluation.readiness import Evaluation, evaluate
from agentready.llm import (
    AgenticAuditResult,
    AssistantRequest,
    AssistantResponse,
    GeminiClient,
    GeneratedFixes,
    answer_dashboard_question,
    generate_fixes,
    run_agentic_audit,
)

logger = get_logger(__name__)


class ScanRequest(BaseModel, extra="forbid"):
    url: str = Field(min_length=1, max_length=2048)
    max_pages: int | None = Field(default=None, ge=1, le=100, strict=True)


class Job(BaseModel):
    """Short-lived worker status. A finished result lives in the scan database."""

    id: UUID = Field(default_factory=uuid4)
    state: Literal["running", "saving", "completed", "failed", "cancelled"] = "running"
    scan_id: UUID | None = None
    error: str | None = None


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
    # Older stored snapshots predate coverage tracking.
    discovered: int | None = None
    succeeded: int | None = None
    skipped: int | None = None
    stop_reason: str | None = None
    urls: list[Outcome] = Field(default_factory=list)
    sitemap: SitemapStats | None = None
    warnings: list[str] = Field(default_factory=list)
    evaluation: Evaluation | None = None
    retries: int = 0
    crawl_ms: int = 0


class Snapshot(Summary):
    report: Report


def summarize(
    result: CrawlReport, progress: Callable[[str], None] | None = None
) -> Report:
    """Persist paths and aggregate evidence only. Omit query strings and HTML."""
    pages = [
        PageResult(path=urlsplit(p.url).path, score=score_page(p)) for p in result.pages
    ]
    evaluation = evaluate(result, progress)
    return Report(
        pages=pages,
        site_score=evaluation.score,
        evaluation=evaluation,
        retries=result.retries,
        crawl_ms=result.elapsed_ms,
        attempted=result.attempted,
        failed=result.failed,
        blocked=result.blocked,
        duplicates=result.duplicates,
        discovered=result.discovered,
        succeeded=result.succeeded,
        skipped=result.skipped,
        stop_reason=result.stop_reason,
        urls=result.urls,
        sitemap=result.sitemap,
        warnings=result.warnings,
    )


def origin(value: str) -> str:
    """Require the root of an approved site for comparable scans."""
    url = validate_url(value)
    if urlsplit(url).path != "/" or "?" in url or "#" in value:
        raise ValueError("Expected an origin.")
    return url


def create_app(
    settings: Settings | None = None,
    *,
    gemini_client: GeminiClient | None = None,
) -> FastAPI:
    """Create one connection pool per application process."""
    config = settings or get_settings()
    require_single_worker(shared_store_configured=False)
    production = config.environment == "production"
    if production and config.debug:
        raise ValueError("Disable DEBUG in production.")
    token = config.api_token.get_secret_value() if config.api_token else ""
    if not token.isascii() or len(token) < 32 or not token.isalnum():
        raise ValueError("Set API_TOKEN to at least 32 random alphanumeric characters.")
    approved = {
        origin(item.strip())
        for item in config.approved_origins.split(",")
        if item.strip()
    }
    engine = storage.database(config)
    llm = gemini_client or GeminiClient(config, ledger=Ledger(engine, config))
    busy = asyncio.Lock()
    jobs: dict[UUID, Job] = {}
    workers: dict[UUID, asyncio.Task[None]] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        try:
            purged = (
                await asyncio.to_thread(
                    storage.purge_expired, engine, config.scan_retention_days
                )
                if config.scan_retention_purge_enabled
                else 0
            )
            if purged:
                logger.info(
                    '{"event":"retention_purge","deleted":%d,"retention_days":%d}',
                    purged,
                    config.scan_retention_days,
                )
        except SQLAlchemyError:
            logger.warning("retention_purge_skipped")
        try:
            yield
        finally:
            for key, worker in workers.items():
                if jobs[key].state == "running":
                    worker.cancel()
            await asyncio.gather(*workers.values(), return_exceptions=True)
            engine.dispose()

    app = FastAPI(
        title="AgentReady",
        lifespan=lifespan,
        openapi_url=None if production else "/openapi.json",
    )
    app.add_middleware(BodyLimit)
    scans = Budget(config.scans_per_minute)
    reads = Budget(config.reads_per_minute)
    ai_calls = Budget(config.gemini_requests_per_minute)
    per_client = KeyedBudget(max(config.reads_per_minute, 30))
    denials = Budget(30)

    def screen(request: Request) -> Response | None:
        """Authenticate before decoding request bodies. Never trust forwarded IPs."""
        path = request.scope["path"].removeprefix(request.scope.get("root_path", ""))
        if path in {
            "/health/live",
            "/health/ready",
            "/docs",
            "/docs/oauth2-redirect",
            "/redoc",
            "/openapi.json",
        }:
            return None
        credentials = request.headers.getlist("authorization")
        valid = len(credentials) == 1 and compare_digest(
            credentials[0].encode(), f"Bearer {token}".encode()
        )
        write = request.method == "POST"
        ai_route = (
            write
            and path.startswith("/scans/")
            and (path.endswith("/analyze") or path.endswith("/assistant"))
        )
        budget = (
            (ai_calls if ai_route else scans if write else reads) if valid else denials
        )
        wait = budget.retry_after()
        if wait:
            return JSONResponse(
                {"detail": "Request limit reached."},
                429,
                headers={"Retry-After": str(wait)},
            )
        if not valid:
            return JSONResponse(
                {"detail": "Authentication required."},
                401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        if write:
            length = request.headers.get("content-length")
            if length and (
                len(length) > 10
                or not length.isascii()
                or not length.isdecimal()
                or int(length) > MAX_BODY
            ):
                return JSONResponse({"detail": "Request too large."}, 413)
            media = (
                request.headers.get("content-type", "")
                .partition(";")[0]
                .strip()
                .lower()
            )
            if (
                media != "application/json"
                or request.headers.get("content-encoding", "identity") != "identity"
            ):
                return JSONResponse({"detail": "Expected uncompressed JSON."}, 415)
        return None

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": "Invalid request."}, 422)

    @app.exception_handler(SQLAlchemyError)
    async def unavailable(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.error("Database unavailable")
        return JSONResponse({"detail": "Storage unavailable."}, 503)

    @app.middleware("http")
    async def observe(request: Request, call_next: RequestResponseEndpoint) -> Response:
        start = monotonic()
        # Client correlation headers can contain secrets or forged log fields.
        req_id = str(uuid4())
        ckey = hash_client_key(request.client.host if request.client else "unknown")
        response = screen(request)
        if response is None and per_client.retry_after(ckey):
            response = JSONResponse(
                {"detail": "Client limit reached."},
                429,
                headers={"Retry-After": "10"},
            )
        if response is None:
            response = await call_next(request)
        route = request.scope.get("route")
        logger.info(
            '{"event":"http_request","request_id":"%s","route":"%s","status":%d,"duration_ms":%.1f}',
            req_id,
            getattr(route, "path", "unknown"),
            response.status_code,
            1000 * (monotonic() - start),
        )
        response.headers["X-Request-ID"] = req_id
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready() -> dict[str, str]:
        storage.ready(engine)
        return {"status": "ready"}

    @app.get("/scans")
    def history(
        limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=100000)
    ) -> list[Summary]:
        return [
            Summary.model_validate(row)
            for row in storage.history(engine, limit, offset)
        ]

    @app.get("/scans/{key}")
    def detail(key: UUID) -> Snapshot:
        row = storage.get_scan(engine, key)
        if not row:
            raise HTTPException(404, "Scan not found.")
        return Snapshot.model_validate(row)

    @app.post("/ai/pause")
    def pause_ai() -> dict[str, bool]:
        """Stop new reservations across workers without exposing a remote enable action."""
        if llm.ledger is None:
            raise HTTPException(503, "Usage storage unavailable.")
        llm.ledger.switch(False)
        return {"paused": True}

    @app.get("/ai/status")
    def ai_status() -> dict[str, object]:
        return llm.status()

    @app.get("/ai/usage")
    def ai_usage(days: int = Query(30, ge=1, le=365)) -> dict[str, object]:
        """Return persisted daily per-route LLM spend ledger [F7]."""
        try:
            rows = storage.daily_llm_summary(engine, days=days)
        except SQLAlchemyError:
            rows = []
        return {
            "days": days,
            "daily_token_limit": llm.daily_budget.limit,
            "daily_tokens_used": llm.daily_usage(),
            "gemini_enabled": llm.enabled,
            "ledger": rows,
        }

    def _persist_usage(route: str, stats: object) -> None:
        try:
            storage.record_llm_usage(
                engine,
                route,
                requests=int(getattr(stats, "requests", 0)),
                prompt_tokens=int(getattr(stats, "prompt_tokens", 0)),
                output_tokens=int(getattr(stats, "output_tokens", 0)),
                total_tokens=int(getattr(stats, "total_tokens", 0)),
                estimated_cost_usd=float(getattr(stats, "estimated_cost_usd", 0.0)),
            )
        except SQLAlchemyError:
            logger.warning("usage_ledger_write_skipped")

    @app.get("/metrics")
    def metrics() -> dict[str, object]:
        """Minimal operator telemetry snapshot for monitoring and spend alerts."""
        return {
            "llm_configured": llm.configured,
            "llm_enabled": llm.enabled,
            "llm_requests": llm.usage.requests,
            "llm_tokens_total": llm.usage.total_tokens,
            "llm_estimated_cost_usd": llm.usage.estimated_cost_usd,
            "daily_tokens_used": llm.daily_usage(),
            "daily_token_limit": llm.daily_budget.limit,
            "active_jobs": sum(j.state == "running" for j in jobs.values()),
        }

    @app.post("/scans/{key}/analyze")
    async def analyze_scan(key: UUID) -> AgenticAuditResult:
        """Run Gemini reasoning over an immutable stored scan snapshot."""
        snapshot = await asyncio.to_thread(detail, key)
        result = await run_agentic_audit(
            snapshot.report,
            llm,
            target=snapshot.target,
        )
        await asyncio.to_thread(_persist_usage, "analyze", result.usage)
        return result

    @app.post("/scans/{key}/assistant")
    async def assist_scan(key: UUID, payload: AssistantRequest) -> AssistantResponse:
        """Answer a contextual operator question grounded in one stored scan."""
        snapshot = await asyncio.to_thread(detail, key)
        result = await answer_dashboard_question(
            snapshot.report,
            payload,
            llm,
            target=snapshot.target,
        )
        await asyncio.to_thread(_persist_usage, "assistant", result.usage)
        return result

    @app.post("/scans/{key}/fixes")
    async def fixes_for_scan(key: UUID) -> GeneratedFixes:
        """Generate grounded llms.txt, JSON-LD and meta-tag snippets [F4]."""
        snapshot = await asyncio.to_thread(detail, key)
        result = await generate_fixes(snapshot.report, llm, target=snapshot.target)
        await asyncio.to_thread(_persist_usage, "fixes", result.usage)
        return result

    def validated(payload: ScanRequest) -> tuple[str, int | None]:
        try:
            url = origin(payload.url)
        except (AgentReadyError, ValueError):
            raise HTTPException(422, "Enter a valid website origin.") from None
        if url not in approved:
            raise HTTPException(403, "Origin is not approved.")
        budget = payload.max_pages or config.max_pages
        if (
            budget is not None
            and config.max_pages is not None
            and budget > config.max_pages
        ):
            raise HTTPException(422, "Page limit exceeds server budget.")
        if busy.locked() or workers:
            raise HTTPException(429, "Scan already running.")
        return url, budget

    async def execute(url: str, budget: int | None, job: Job | None = None) -> Snapshot:
        async with busy:
            try:
                async with (
                    Fetcher(config.model_copy(update={"max_pages": budget})) as client,
                ):
                    report = await asyncio.to_thread(
                        summarize, await crawl(url, client, timeout=90)
                    )
            except TimeoutError:
                raise HTTPException(504, "Scan timed out.") from None
            except AgentReadyError:
                raise HTTPException(502, "Unable to verify website policy.") from None
            # Keep blocking database work off the event loop and outside network I/O.
            if job:
                job.state = "saving"
            try:
                key = await asyncio.to_thread(
                    storage.save_scan,
                    engine,
                    url,
                    report.model_dump(mode="json"),
                    limit=config.scan_storage_limit,
                )
            except storage.StorageFull:
                raise HTTPException(507, "Scan storage limit reached.") from None
            return await asyncio.to_thread(detail, key)

    @app.post("/scans", status_code=201)
    async def scan(payload: ScanRequest) -> Snapshot:
        return await execute(*validated(payload))

    async def run(job: Job, url: str, budget: int | None) -> None:
        try:
            snapshot = await execute(url, budget, job)
            job.scan_id = snapshot.id
            job.state = "completed"
        except asyncio.CancelledError:
            job.state = "cancelled"
            raise
        except Exception as exc:
            job.state = "failed"
            job.error = (
                exc.detail if isinstance(exc, HTTPException) else "Scan worker failed."
            )
        finally:
            logger.info("scan_job id=%s state=%s", job.id, job.state)

    @app.post("/jobs", status_code=202)
    async def submit(payload: ScanRequest) -> Job:
        """Reserve capacity before yielding so two submissions cannot race."""
        url, budget = validated(payload)
        job = Job()
        if len(jobs) >= 100:
            del jobs[next(iter(jobs))]
        jobs[job.id] = job
        worker = asyncio.create_task(run(job, url, budget))
        workers[job.id] = worker
        worker.add_done_callback(lambda _: workers.pop(job.id, None))
        return job

    @app.get("/jobs/{key}")
    async def status(key: UUID) -> Job:
        if key not in jobs:
            raise HTTPException(404, "Job not found.")
        return jobs[key]

    @app.delete("/jobs/{key}")
    async def cancel(key: UUID) -> Job:
        job = await status(key)
        if job.state != "running":
            raise HTTPException(409, "Job is no longer cancellable.")
        job.state = "cancelled"
        worker = workers[key]
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        return job

    return app
