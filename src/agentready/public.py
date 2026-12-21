"""Stateless public scanner. No operator routes, credentials or database access."""

import asyncio
import json
from collections import OrderedDict
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from ipaddress import ip_address
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from starlette.types import Receive, Scope, Send

from agentready.analyzer.crawler import CrawlReport, Outcome, crawl
from agentready.analyzer.fetcher import Fetcher
from agentready.analyzer.validator import validate_url
from agentready.api import Report, summarize
from agentready.core.config import Settings, get_settings
from agentready.core.exceptions import AgentReadyError
from agentready.core.limits import MAX_BODY, Budget
from agentready.core.logger import get_logger
from agentready.llm import (
    AgenticAuditResult,
    AssistantMessage,
    AssistantRequest,
    AssistantResponse,
    GeminiClient,
    answer_dashboard_question,
    run_agentic_audit,
)

logger = get_logger(__name__)
MAX_AI_BODY = 262_144
_CACHE_TTL_SECONDS = 900
_CACHE_MAX_SCANS = 32


class Target(BaseModel, extra="forbid"):
    url: str = Field(min_length=1, max_length=2048)


class PublicAIAnalyzeRequest(BaseModel, extra="forbid"):
    scan_id: str | None = Field(default=None, max_length=64)
    target: str | None = Field(default=None, max_length=2048)
    report: Report | None = None


class PublicAIAssistantRequest(BaseModel, extra="forbid"):
    scan_id: str | None = Field(default=None, max_length=64)
    target: str | None = Field(default=None, max_length=2048)
    report: Report | None = None
    question: str = Field(min_length=2, max_length=1200)
    history: list[AssistantMessage] = Field(default_factory=list, max_length=10)


class _ScanCacheEntry:
    __slots__ = ("expires_at", "target", "report", "crawl_report")

    def __init__(
        self,
        *,
        target: str,
        report: Report,
        crawl_report: CrawlReport,
        ttl_seconds: int = _CACHE_TTL_SECONDS,
    ) -> None:
        self.expires_at = monotonic() + ttl_seconds
        self.target = target
        self.report = report
        self.crawl_report = crawl_report


def destination(raw: str) -> str:
    """Only accept named public websites on their standard ports."""
    url = validate_url(raw)
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (
        parts.port
        or parts.query
        or "." not in host
        or host.endswith(
            (
                ".local",
                ".internal",
                ".localhost",
                ".home.arpa",
                ".onion",
                ".invalid",
                ".test",
            )
        )
    ):
        raise ValueError("Unsupported destination.")
    try:
        ip_address(host)
    except ValueError:
        return url
    raise ValueError("IP literals are unsupported.")


async def read_json_body(request: Request, *, max_bytes: int = MAX_BODY) -> bytes:
    """Bound streamed JSON input before decoding it."""
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "application/json"
        or "content-encoding" in request.headers
    ):
        raise HTTPException(415, "Expected uncompressed JSON.")
    data = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(data) + len(chunk) > max_bytes:
                    raise HTTPException(413, "Request too large.")
                data.extend(chunk)
        return bytes(data)
    except TimeoutError:
        raise HTTPException(408, "Request timed out.") from None


async def read_target(request: Request) -> str:
    """Bound streamed input before asking the JSON decoder to parse it."""
    data = await read_json_body(request, max_bytes=MAX_BODY)
    try:
        return destination(Target.model_validate_json(data).url)
    except (AgentReadyError, ValueError, ValidationError):
        raise HTTPException(
            422,
            "Enter a public website without credentials, query strings or custom ports.",
        ) from None


def _empty_message(result: CrawlReport) -> str:
    """Offer an actionable explanation even when no HTML could be scored."""
    if result.stop_reason == "robots_denied":
        return "This site's robots policy blocks the requested page."
    if result.stop_reason == "access_restricted":
        return "The site requires authorization or returned an access challenge. Scanning stopped."
    if result.stop_reason == "rate_limited":
        return "The website requested a pause. Please try again later."
    if result.stop_reason == "deadline":
        return "The scan deadline expired before any pages were analyzed."
    if result.failures:
        first = result.failures[0]
        if first.status:
            return f"No accessible HTML pages. The first request returned HTTP {first.status}."
        if first.reason == "WebsiteTimeoutError":
            return "The website timed out before returning HTML."
    return (
        "No accessible HTML pages. Check the final address, redirects and robots rules."
    )


def create_public_app(
    settings: Settings | None = None,
    *,
    gemini_client: GeminiClient | None = None,
) -> FastAPI:
    """Use a single worker with fixed ceilings even if operator settings are larger."""
    config = settings or get_settings()
    origins = [
        item.strip() for item in config.public_origins.split(",") if item.strip()
    ]
    for item in origins:
        parts = urlsplit(item)
        if (
            (
                parts.scheme != "https"
                and item not in ("http://localhost:3000", "http://127.0.0.1:3000")
            )
            or not parts.hostname
            or parts.path
            or parts.query
            or parts.fragment
            or "@" in item
            or "*" in item
        ):
            raise ValueError("Invalid public frontend origin.")
    limits = config.model_copy(
        update={
            # Only a dedicated operator worker may opt into browser execution.
            "render_pages": 0,
            "max_concurrency": 1,
            "max_response_bytes": min(config.max_response_bytes, 750_000),
            "max_redirects": min(config.max_redirects, 3),
            "request_timeout": min(config.request_timeout, 8),
        }
    )
    app = FastAPI(openapi_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )
    requests = Budget(60)
    scans = Budget(min(config.scans_per_minute, 12))
    # Cap user-facing AI invocations separately from per-turn Gemini SDK calls.
    ai_budget = Budget(min(config.scans_per_minute, 6))
    llm = gemini_client or GeminiClient(config)
    targets: dict[str, Budget] = {}
    active: set[str] = set()
    active_ai = 0
    scan_cache: OrderedDict[str, _ScanCacheEntry] = OrderedDict()

    def cache_scan(
        scan_id: str, target: str, report: Report, crawl_report: CrawlReport
    ) -> None:
        now = monotonic()
        expired = [k for k, v in scan_cache.items() if v.expires_at <= now]
        for k in expired:
            del scan_cache[k]
        scan_cache[scan_id] = _ScanCacheEntry(
            target=target, report=report, crawl_report=crawl_report
        )
        scan_cache.move_to_end(scan_id)
        while len(scan_cache) > _CACHE_MAX_SCANS:
            scan_cache.popitem(last=False)

    def resolve_scan_context(
        scan_id: str | None,
        target: str | None,
        report: Report | None,
    ) -> tuple[str, Report, CrawlReport | None]:
        """Prefer server-side cached crawl snapshots; fall back to validated report JSON."""
        if scan_id and scan_id in scan_cache:
            entry = scan_cache[scan_id]
            if entry.expires_at > monotonic():
                scan_cache.move_to_end(scan_id)
                return entry.target, entry.report, entry.crawl_report
            del scan_cache[scan_id]
        if report is None:
            raise HTTPException(
                404,
                "Scan snapshot expired or unavailable. Provide the report data to analyze.",
            )
        if len(report.pages) > 100:
            raise HTTPException(422, "Too many pages for public AI analysis.")
        safe_target = (target or "").partition("?")[0].strip()[:2048]
        return safe_target, report, None

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/ai/status")
    async def ai_status(request: Request) -> dict[str, object]:
        origin_header = request.headers.get("origin")
        if origin_header is not None and origin_header not in origins:
            raise HTTPException(403, "Origin not allowed.")
        reserve(requests)
        return llm.status()

    def reserve(budget: Budget) -> None:
        retry = budget.retry_after()
        if retry:
            raise HTTPException(
                429, "Scan limit reached.", headers={"Retry-After": str(retry)}
            )

    @app.post("/v1/analyze")
    async def analyze(request: Request) -> StreamingResponse:
        if request.headers.get("origin") not in origins:
            raise HTTPException(403, "Origin not allowed.")
        reserve(requests)
        url = await read_target(request)
        host = urlsplit(url).netloc
        if host in active or len(active) >= 2:
            raise HTTPException(429, "Scanner busy.", headers={"Retry-After": "10"})
        reserve(scans)
        # Bound host accounting independently of spoofable forwarding headers.
        if len(targets) >= 128 and host not in targets:
            del targets[next(iter(targets))]
        reserve(targets.setdefault(host, Budget(2)))
        scan_id = str(uuid4())

        class ScanStream(StreamingResponse):
            async def __call__(
                self, scope: Scope, receive: Receive, send: Send
            ) -> None:
                # Even a disconnect before the iterator starts must free the reservation.
                try:
                    await super().__call__(scope, receive, send)
                finally:
                    try:
                        await self.body_iterator.aclose()
                    finally:
                        active.discard(host)

        async def stream() -> AsyncIterator[bytes]:
            events: asyncio.Queue[dict] = asyncio.Queue()

            def emit(stage: str, **details: object) -> None:
                events.put_nowait({"stage": stage, **details})

            async def produce() -> None:
                try:
                    async with Fetcher(limits) as client:
                        emit("checking_policy")
                        try:
                            result = await crawl(url, client, progress=emit, timeout=30)
                        except AgentReadyError:
                            result = CrawlReport(
                                stop_reason="policy_unavailable",
                                blocked=1,
                                urls=[
                                    Outcome(
                                        path=urlsplit(url).path,
                                        reason="policy_unavailable",
                                    )
                                ],
                            )

                        def progress(stage: str) -> None:
                            # Evaluation runs on a worker thread. Only the loop owns the queue.
                            loop.call_soon_threadsafe(emit, stage)

                        loop = asyncio.get_running_loop()
                        emit("scoring")
                        report = await asyncio.to_thread(summarize, result, progress)
                        if result.pages:
                            cache_scan(scan_id, url, report, result)
                        # A fast worker may finish before its future is awaited.
                        # Drain queued progress callbacks before the terminal event.
                        await asyncio.sleep(0)
                        details = {}
                        if not result.pages:
                            details["message"] = (
                                "Unable to verify access under the website's robots policy."
                                if result.stop_reason == "policy_unavailable"
                                else _empty_message(result)
                            )
                        emit(
                            "complete" if result.pages else "error",
                            **details,
                            scan={
                                "id": scan_id,
                                "created_at": datetime.now(UTC).isoformat(),
                                "target": url,
                                "score": report.site_score,
                                "report": report.model_dump(mode="json"),
                            },
                        )
                except TimeoutError:
                    emit("error", message="The website took too long to respond.")
                except AgentReadyError:
                    emit(
                        "error",
                        message="Could not verify access. Check the final website address and robots policy.",
                    )
                except Exception as exc:
                    logger.warning("Scan failed (%s)", type(exc).__name__)
                    emit("error", message="Unable to analyze this site.")

            task = asyncio.create_task(produce())
            try:
                while True:
                    event = await events.get()
                    yield (json.dumps(event) + "\n").encode()
                    if event["stage"] in ("complete", "error"):
                        logger.info(
                            "public_scan id=%s stage=%s", scan_id, event["stage"]
                        )
                        return
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        # No await between the admission check and reservation.
        active.add(host)
        return ScanStream(
            stream(),
            media_type="application/x-ndjson",
            headers={
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
                "X-Content-Type-Options": "nosniff",
                "X-Request-ID": scan_id,
            },
        )

    @app.post("/v1/ai/analyze")
    async def ai_analyze(request: Request) -> AgenticAuditResult:
        nonlocal active_ai
        if request.headers.get("origin") not in origins:
            raise HTTPException(403, "Origin not allowed.")
        reserve(requests)
        raw = await read_json_body(request, max_bytes=MAX_AI_BODY)
        try:
            payload = PublicAIAnalyzeRequest.model_validate_json(raw)
        except ValidationError:
            raise HTTPException(422, "Invalid AI analysis request.") from None
        target, report, crawl_report = resolve_scan_context(
            payload.scan_id, payload.target, payload.report
        )
        if active_ai >= 2:
            raise HTTPException(429, "AI analyzer busy.", headers={"Retry-After": "10"})
        reserve(ai_budget)
        active_ai += 1
        try:
            return await run_agentic_audit(
                report, llm, target=target, crawl_report=crawl_report
            )
        finally:
            active_ai -= 1

    @app.post("/v1/ai/assistant")
    async def ai_assistant(request: Request) -> AssistantResponse:
        nonlocal active_ai
        if request.headers.get("origin") not in origins:
            raise HTTPException(403, "Origin not allowed.")
        reserve(requests)
        raw = await read_json_body(request, max_bytes=MAX_AI_BODY)
        try:
            payload = PublicAIAssistantRequest.model_validate_json(raw)
        except ValidationError:
            raise HTTPException(422, "Invalid assistant request.") from None
        target, report, crawl_report = resolve_scan_context(
            payload.scan_id, payload.target, payload.report
        )
        if active_ai >= 2:
            raise HTTPException(
                429, "AI assistant busy.", headers={"Retry-After": "10"}
            )
        reserve(ai_budget)
        active_ai += 1
        try:
            return await answer_dashboard_question(
                report,
                AssistantRequest(question=payload.question, history=payload.history),
                llm,
                target=target,
                crawl_report=crawl_report,
            )
        finally:
            active_ai -= 1

    return app
