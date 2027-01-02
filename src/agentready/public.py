"""Public scanner holding server-side Gemini credentials with strict capability gating.

No operator routes, scan history database, or debug docs are exposed here.
Public AI routes accept only a server-cached scan_id paired with a short-lived
HMAC-SHA256 capability token issued at scan completion.
"""

import asyncio
import hmac
import json
import secrets
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from ipaddress import ip_address
from time import monotonic, time
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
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
from agentready.core.limits import (
    MAX_BODY,
    Budget,
    DailyTokenBudget,
    InMemoryDailyBudget,
    KeyedBudget,
    hash_client_key,
    require_single_worker,
)
from agentready.core.logger import get_logger
from agentready.llm import (
    AgenticAuditResult,
    AssistantMessage,
    AssistantRequest,
    AssistantResponse,
    GeminiClient,
    GeneratedFixes,
    answer_dashboard_question,
    generate_fixes,
    run_agentic_audit,
)

logger = get_logger(__name__)
MAX_AI_BODY = 16_384
_CACHE_TTL_SECONDS = 900
_CACHE_MAX_SCANS = 8
TurnstileVerifier = Callable[[str], Awaitable[bool]]


class Target(BaseModel, extra="forbid"):
    url: str = Field(min_length=1, max_length=2048)
    turnstile_token: str | None = Field(default=None, max_length=2048)


class PublicAIAnalyzeRequest(BaseModel, extra="forbid"):
    scan_id: str = Field(min_length=1, max_length=64)
    ai_token: str = Field(min_length=1, max_length=256)


class PublicAIAssistantRequest(BaseModel, extra="forbid"):
    scan_id: str = Field(min_length=1, max_length=64)
    ai_token: str = Field(min_length=1, max_length=256)
    question: str = Field(min_length=2, max_length=1200)
    history: list[AssistantMessage] = Field(default_factory=list, max_length=10)


class _ScanCacheEntry:
    __slots__ = ("expires_at", "target", "report", "crawl_report", "uses")

    def __init__(
        self,
        *,
        target: str,
        report: Report,
        crawl_report: CrawlReport,
        ttl_seconds: int = _CACHE_TTL_SECONDS,
    ) -> None:
        self.expires_at = monotonic() + ttl_seconds
        self.uses = 0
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


async def read_target_payload(request: Request) -> tuple[str, str | None]:
    """Validate streamed scan target and optional Turnstile token."""
    data = await read_json_body(request, max_bytes=MAX_BODY)
    try:
        parsed = Target.model_validate_json(data)
        return destination(parsed.url), parsed.turnstile_token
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


async def _verify_turnstile_remote(secret: str, token: str, hostname: str) -> bool:
    """Verify a Cloudflare Turnstile response token server-side."""
    try:
        async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
            resp = await client.post(
                "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                data={"secret": secret, "response": token},
            )
        if resp.status_code != 200:
            return False
        body = resp.json()
        return bool(
            isinstance(body, dict)
            and body.get("success") is True
            and hostname
            and body.get("hostname") == hostname
            and body.get("action") == "agentready_scan"
        )
    except (httpx.HTTPError, ValueError):
        return False


def create_public_app(
    settings: Settings | None = None,
    *,
    gemini_client: GeminiClient | None = None,
    turnstile_verifier: TurnstileVerifier | None = None,
    daily_budget: DailyTokenBudget | None = None,
) -> FastAPI:
    """Use a single worker with fixed ceilings and capability-gated AI endpoints."""
    config = settings or get_settings()
    require_single_worker(shared_store_configured=False)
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
        expose_headers=["X-AgentReady-AI", "X-Request-ID", "Retry-After"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        # Client correlation headers can contain secrets or forged log fields.
        req_id = str(uuid4())
        request.state.request_id = req_id
        started = monotonic()
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Request-ID", req_id)
        response.headers["X-AgentReady-AI"] = "1"
        logger.info(
            json.dumps(
                {
                    "event": "http_request",
                    "request_id": req_id,
                    "route": getattr(request.scope.get("route"), "path", "unknown"),
                    "method": request.method,
                    "status": response.status_code,
                    "duration_ms": round(1000 * (monotonic() - started), 1),
                }
            )
        )
        return response

    signing_key = (
        config.public_ai_token_secret.get_secret_value().encode("utf-8")
        if config.public_ai_token_secret
        else secrets.token_bytes(32)
    )
    turnstile_secret = (
        config.turnstile_secret_key.get_secret_value().strip()
        if config.turnstile_secret_key
        else ""
    )

    # Public provider traffic is locked until an approved release. Only offline
    # dependency-injected clients can exercise this contract outside production.
    offline = gemini_client is not None and config.environment != "production"
    scope = "analyze,assistant,fixes,share" if offline else "share"

    def issue_ai_token(scan_id: str) -> str:
        exp = int(time()) + _CACHE_TTL_SECONDS
        data = f"v1:{scan_id}:{exp}:{scope}".encode()
        return f"{exp}.{scope}." + hmac.digest(signing_key, data, "sha256").hex()

    def verify_ai_token(scan_id: str, token: str, operation: str) -> bool:
        parts = token.split(".")
        if len(parts) != 3 or not token.isascii():
            return False
        expiry, allowed, signature = parts
        if not expiry.isdecimal() or int(expiry) <= int(time()):
            return False
        data = f"v1:{scan_id}:{expiry}:{allowed}".encode()
        expected = hmac.digest(signing_key, data, "sha256").hex()
        return (
            hmac.compare_digest(signature, expected)
            and allowed == scope
            and operation in allowed.split(",")
        )

    def client_key(request: Request) -> str:
        host = request.client.host if request.client else "unknown"
        return hash_client_key(host)

    # Do not open a production quota store for a disabled integration.
    resolved_daily = daily_budget or InMemoryDailyBudget(0)

    requests = Budget(60)
    per_client_requests = KeyedBudget(20)
    scans = Budget(min(config.scans_per_minute, 12))
    per_client_scans = KeyedBudget(min(config.scans_per_minute, 4))
    # Cap user-facing AI invocations separately from per-turn Gemini SDK calls.
    ai_budget = Budget(min(config.scans_per_minute, 6))
    per_client_ai = KeyedBudget(min(config.scans_per_minute, 3))
    llm = gemini_client or GeminiClient(config, daily_budget=resolved_daily)
    targets: dict[str, Budget] = {}
    active: set[str] = set()
    active_ai = 0
    scan_cache: OrderedDict[str, _ScanCacheEntry] = OrderedDict()
    # Bounded in-memory store for shareable permalinks when stateless [F5].
    share_cache: OrderedDict[str, tuple[float, dict[str, object]]] = OrderedDict()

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

    def resolve_cached_scan(scan_id: str) -> tuple[str, Report, CrawlReport]:
        entry = scan_cache.get(scan_id)
        if entry is None:
            raise HTTPException(404, "Scan snapshot expired or unavailable.")
        if entry.expires_at <= monotonic():
            del scan_cache[scan_id]
            raise HTTPException(404, "Scan snapshot expired or unavailable.")
        scan_cache.move_to_end(scan_id)
        return entry.target, entry.report, entry.crawl_report

    def reserve(budget: Budget) -> None:
        retry = budget.retry_after()
        if retry:
            raise HTTPException(
                429, "Scan limit reached.", headers={"Retry-After": str(retry)}
            )

    def reserve_client(keyed: KeyedBudget, key: str) -> None:
        retry = keyed.retry_after(key)
        if retry:
            raise HTTPException(
                429, "Client limit reached.", headers={"Retry-After": str(retry)}
            )

    def reserve_ai(ckey: str, scan_id: str) -> None:
        reserve_client(per_client_ai, ckey)
        reserve(ai_budget)
        entry = scan_cache[scan_id]
        if entry.uses >= config.gemini_per_scan_limit:
            raise HTTPException(
                429,
                "Scan allowance reached. Your deterministic report remains available.",
            )
        entry.uses += 1

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/ai/status")
    async def ai_status(request: Request) -> dict[str, object]:
        origin_header = request.headers.get("origin")
        if origin_header is not None and origin_header not in origins:
            raise HTTPException(403, "Origin not allowed.")
        reserve_client(per_client_requests, client_key(request))
        reserve(requests)
        return llm.public_status() if offline else {"configured": False, "model": None}

    @app.post("/v1/analyze")
    async def analyze(request: Request) -> StreamingResponse:
        if request.headers.get("origin") not in origins:
            raise HTTPException(403, "Origin not allowed.")
        ckey = client_key(request)
        reserve_client(per_client_requests, ckey)
        reserve(requests)
        url, turnstile_token = await read_target_payload(request)
        # Charge attempts before any upstream verification, including failed challenges.
        reserve_client(per_client_scans, ckey)
        reserve(scans)
        if turnstile_secret or turnstile_verifier is not None:
            if not turnstile_token:
                raise HTTPException(403, "Bot verification required.")
            verified = (
                await turnstile_verifier(turnstile_token)
                if turnstile_verifier is not None
                else await _verify_turnstile_remote(
                    turnstile_secret,
                    turnstile_token,
                    urlsplit(request.headers["origin"]).hostname or "",
                )
            )
            if not verified:
                raise HTTPException(403, "Bot verification failed.")
        host = urlsplit(url).netloc
        if host in active or len(active) >= 2:
            raise HTTPException(429, "Scanner busy.", headers={"Retry-After": "10"})
        # Bound host accounting independently of spoofable forwarding headers.
        if len(targets) >= 128 and host not in targets:
            del targets[next(iter(targets))]
        reserve(targets.setdefault(host, Budget(2)))
        scan_id = str(request.state.request_id)

        class ScanStream(StreamingResponse):
            async def __call__(
                self, scope: Scope, receive: Receive, send: Send
            ) -> None:
                # Even a disconnect before the iterator starts must free the reservation.
                try:
                    await super().__call__(scope, receive, send)
                finally:
                    try:
                        aclose = getattr(self.body_iterator, "aclose", None)
                        if aclose is not None:
                            await aclose()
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
                            result = await crawl(
                                url,
                                client,
                                progress=emit,
                                timeout=config.public_crawl_seconds,
                            )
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
                        ai_token: str | None = None
                        if result.pages and config.environment != "production":
                            cache_scan(scan_id, url, report, result)
                            ai_token = issue_ai_token(scan_id)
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
                        scan_payload: dict[str, object] = {
                            "id": scan_id,
                            "created_at": datetime.now(UTC).isoformat(),
                            "target": url,
                            "score": report.site_score,
                            "report": report.model_dump(mode="json"),
                        }
                        if ai_token is not None:
                            scan_payload["ai_token"] = ai_token
                        emit(
                            "complete" if result.pages else "error",
                            **details,
                            scan=scan_payload,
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
                            json.dumps(
                                {
                                    "event": "public_scan",
                                    "request_id": scan_id,
                                    "stage": event["stage"],
                                    "stop_reason": (
                                        event.get("scan", {})
                                        .get("report", {})
                                        .get("stop_reason")
                                    ),
                                }
                            )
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

    @app.post("/v1/ai/analyze", response_model_exclude={"usage"})
    async def ai_analyze(request: Request) -> AgenticAuditResult:
        nonlocal active_ai
        if request.headers.get("origin") not in origins:
            raise HTTPException(403, "Origin not allowed.")
        ckey = client_key(request)
        reserve_client(per_client_requests, ckey)
        reserve(requests)
        raw = await read_json_body(request, max_bytes=MAX_AI_BODY)
        try:
            payload = PublicAIAnalyzeRequest.model_validate_json(raw)
        except ValidationError:
            raise HTTPException(422, "Invalid AI analysis request.") from None
        # Verify capability token BEFORE reserving AI budget or active slots.
        if not verify_ai_token(payload.scan_id, payload.ai_token, "analyze"):
            raise HTTPException(403, "Invalid or expired scan capability token.")
        target, report, crawl_report = resolve_cached_scan(payload.scan_id)
        if active_ai >= 2:
            raise HTTPException(429, "AI analyzer busy.", headers={"Retry-After": "10"})
        reserve_ai(ckey, payload.scan_id)
        active_ai += 1
        try:
            result = await run_agentic_audit(
                report, llm, target=target, crawl_report=crawl_report
            )
            logger.info(
                json.dumps(
                    {
                        "event": "public_ai_analyze",
                        "scan_id": payload.scan_id,
                        "provider": result.provider,
                        "tokens": result.usage.total_tokens,
                    }
                )
            )
            return result
        finally:
            active_ai -= 1

    @app.post("/v1/ai/assistant", response_model_exclude={"usage"})
    async def ai_assistant(request: Request) -> AssistantResponse:
        nonlocal active_ai
        if request.headers.get("origin") not in origins:
            raise HTTPException(403, "Origin not allowed.")
        ckey = client_key(request)
        reserve_client(per_client_requests, ckey)
        reserve(requests)
        raw = await read_json_body(request, max_bytes=MAX_AI_BODY)
        try:
            payload = PublicAIAssistantRequest.model_validate_json(raw)
        except ValidationError:
            raise HTTPException(422, "Invalid assistant request.") from None
        # Verify capability token BEFORE reserving AI budget or active slots.
        if not verify_ai_token(payload.scan_id, payload.ai_token, "assistant"):
            raise HTTPException(403, "Invalid or expired scan capability token.")
        target, report, crawl_report = resolve_cached_scan(payload.scan_id)
        if active_ai >= 2:
            raise HTTPException(
                429, "AI assistant busy.", headers={"Retry-After": "10"}
            )
        reserve_ai(ckey, payload.scan_id)
        active_ai += 1
        try:
            result = await answer_dashboard_question(
                report,
                AssistantRequest(question=payload.question, history=payload.history),
                llm,
                target=target,
                crawl_report=crawl_report,
            )
            logger.info(
                json.dumps(
                    {
                        "event": "public_ai_assistant",
                        "scan_id": payload.scan_id,
                        "provider": result.provider,
                        "tokens": result.usage.total_tokens,
                    }
                )
            )
            return result
        finally:
            active_ai -= 1

    @app.post("/v1/ai/fixes", response_model_exclude={"usage"})
    async def ai_fixes(request: Request) -> GeneratedFixes:
        nonlocal active_ai
        if request.headers.get("origin") not in origins:
            raise HTTPException(403, "Origin not allowed.")
        ckey = client_key(request)
        reserve_client(per_client_requests, ckey)
        reserve(requests)
        raw = await read_json_body(request, max_bytes=MAX_AI_BODY)
        try:
            payload = PublicAIAnalyzeRequest.model_validate_json(raw)
        except ValidationError:
            raise HTTPException(422, "Invalid fix generation request.") from None
        if not verify_ai_token(payload.scan_id, payload.ai_token, "fixes"):
            raise HTTPException(403, "Invalid or expired scan capability token.")
        target, report, _ = resolve_cached_scan(payload.scan_id)
        if active_ai >= 2:
            raise HTTPException(429, "AI analyzer busy.", headers={"Retry-After": "10"})
        reserve_ai(ckey, payload.scan_id)
        active_ai += 1
        try:
            return await generate_fixes(report, llm, target=target)
        finally:
            active_ai -= 1

    @app.post("/v1/reports", status_code=201)
    async def create_share(request: Request) -> dict[str, object]:
        """Store a sanitized cached scan snapshot under an unguessable permalink [F5]."""
        if request.headers.get("origin") not in origins:
            raise HTTPException(403, "Origin not allowed.")
        ckey = client_key(request)
        reserve_client(per_client_requests, ckey)
        reserve(requests)
        raw = await read_json_body(request, max_bytes=MAX_AI_BODY)
        try:
            payload = PublicAIAnalyzeRequest.model_validate_json(raw)
        except ValidationError:
            raise HTTPException(422, "Invalid share request.") from None
        if not verify_ai_token(payload.scan_id, payload.ai_token, "share"):
            raise HTTPException(403, "Invalid or expired scan capability token.")
        target, report, _ = resolve_cached_scan(payload.scan_id)
        share_id = secrets.token_urlsafe(18)
        snapshot: dict[str, object] = {
            "id": share_id,
            "target": target.partition("?")[0],
            "created_at": datetime.now(UTC).isoformat(),
            "score": report.site_score,
            "report": report.model_dump(mode="json"),
        }
        ttl = 30 * 86_400
        share_cache[share_id] = (monotonic() + ttl, snapshot)
        share_cache.move_to_end(share_id)
        while len(share_cache) > 64:
            share_cache.popitem(last=False)
        return {"id": share_id, "ttl_days": 30, "url_path": f"/v1/reports/{share_id}"}

    @app.get("/v1/reports/{share_id}")
    async def get_share(share_id: str, request: Request) -> dict[str, object]:
        """Return an unexpired sanitized report permalink [F5]."""
        origin_header = request.headers.get("origin")
        if origin_header is not None and origin_header not in origins:
            raise HTTPException(403, "Origin not allowed.")
        reserve_client(per_client_requests, client_key(request))
        reserve(requests)
        entry = share_cache.get(share_id)
        if entry is None:
            raise HTTPException(404, "Report not found or expired.")
        expires_at, snapshot = entry
        if expires_at <= monotonic():
            del share_cache[share_id]
            raise HTTPException(404, "Report not found or expired.")
        return snapshot

    return app
