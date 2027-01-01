"""Production-grade Google Gemini API client with retries, limits and caching."""

import asyncio
import json
import random
from collections.abc import Sequence
from time import perf_counter
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from agentready.core.config import Settings
from agentready.core.exceptions import (
    LLMError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMValidationError,
)
from agentready.core.ledger import Ledger
from agentready.core.limits import Budget, DailyTokenBudget, InMemoryDailyBudget
from agentready.core.logger import get_logger
from agentready.evaluation.suggestions import Evidence
from agentready.llm.cache import ResponseCache, build_cache_key
from agentready.llm.pricing import UsageStats
from agentready.llm.security import (
    UNTRUSTED_POLICY_HEADER,
    make_nonce,
    scrub_secrets,
    wrap_untrusted_data,
)

logger = get_logger(__name__)
T = TypeVar("T", bound=BaseModel)


class FunctionCallPayload(BaseModel):
    """Normalized function call emitted by a Gemini turn."""

    name: str
    args: dict[str, Any] = {}


class TurnResult(BaseModel):
    """Normalized response from one Gemini API generation turn."""

    text: str = ""
    function_calls: list[FunctionCallPayload] = []
    prompt_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    # Preserves raw SDK Content object when available (e.g. thought signatures).
    raw_content: Any = None

    model_config = {"arbitrary_types_allowed": True}


class GeminiBackend(Protocol):
    """Thin adapter around the official google-genai async SDK for testability."""

    async def generate(
        self,
        *,
        model: str,
        contents: Any,
        system_instruction: str,
        temperature: float,
        max_output_tokens: int,
        response_schema: type[BaseModel] | None = None,
        tools: Sequence[dict[str, Any]] | None = None,
    ) -> TurnResult: ...


def _is_retryable(exc: Exception) -> bool:
    """Retry only transient rate-limit, timeout or server-side failures."""
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(code, int) and (code == 429 or 500 <= code < 600):
        return True
    name = type(exc).__name__.lower()
    message = str(exc).lower()
    return (
        "ratelimit" in name
        or "resourceexhausted" in name
        or "unavailable" in name
        or "429" in message
        or "503" in message
        or "504" in message
        or "deadline" in message
        or "temporarily unavailable" in message
    )


class OfficialGeminiBackend:
    """Official google-genai SDK backend using server-side API credentials."""

    def __init__(self, api_key: str) -> None:
        from google import genai

        self._client = genai.Client(
            api_key=api_key, http_options={"retry_options": {"attempts": 1}}
        )

    async def generate(
        self,
        *,
        model: str,
        contents: Any,
        system_instruction: str,
        temperature: float,
        max_output_tokens: int,
        response_schema: type[BaseModel] | None = None,
        tools: Sequence[dict[str, Any]] | None = None,
    ) -> TurnResult:
        from google.genai import types

        config_kwargs: dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": temperature,
            "max_output_tokens": max_output_tokens,
            "thinking_config": types.ThinkingConfig(thinking_budget=0),
        }
        if response_schema is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_schema"] = response_schema
        if tools:
            declarations = [
                types.FunctionDeclaration(
                    name=tool["name"],
                    description=tool["description"],
                    parameters_json_schema=tool["parameters"],
                )
                for tool in tools
            ]
            config_kwargs["tools"] = [types.Tool(function_declarations=declarations)]
            config_kwargs["automatic_function_calling"] = (
                types.AutomaticFunctionCallingConfig(disable=True)
            )
        config = types.GenerateContentConfig(**config_kwargs)
        response = await self._client.aio.models.generate_content(
            model=model,
            contents=contents,
            config=config,
        )
        calls: list[FunctionCallPayload] = []
        for fc in getattr(response, "function_calls", None) or []:
            raw_args = getattr(fc, "args", None)
            calls.append(
                FunctionCallPayload(
                    name=str(getattr(fc, "name", "")),
                    args=dict(raw_args) if isinstance(raw_args, dict) else {},
                )
            )
        meta = getattr(response, "usage_metadata", None)
        prompt_tokens = int(getattr(meta, "prompt_token_count", 0) or 0)
        output_tokens = int(getattr(meta, "candidates_token_count", 0) or 0)
        output_tokens = max(
            output_tokens,
            int(getattr(meta, "total_token_count", 0) or 0) - prompt_tokens,
        )
        if not prompt_tokens or not getattr(meta, "total_token_count", None):
            raise LLMError("Provider usage could not be verified.")
        cached_tokens = int(getattr(meta, "cached_content_token_count", 0) or 0)
        raw_content = None
        candidates = getattr(response, "candidates", None) or []
        if candidates:
            raw_content = getattr(candidates[0], "content", None)
        text = ""
        if not calls:
            try:
                text = getattr(response, "text", None) or ""
            except (ValueError, AttributeError):
                text = ""
        return TurnResult(
            text=text,
            function_calls=calls,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            raw_content=raw_content,
        )


class GeminiClient:
    """Hardened Gemini wrapper providing retries, timeouts, rate limits and caching."""

    def __init__(
        self,
        settings: Settings,
        *,
        backend: GeminiBackend | None = None,
        cache: ResponseCache | None = None,
        rate_limiter: Budget | None = None,
        ledger: Ledger | None = None,
        daily_budget: DailyTokenBudget | None = None,
    ) -> None:
        self.ledger = ledger
        self.settings = settings
        self.model = settings.gemini_model
        self.enabled = settings.gemini_enabled
        self._backend = backend
        self.cache = cache or ResponseCache(
            max_entries=settings.gemini_cache_max_entries,
            ttl_seconds=settings.gemini_cache_ttl_seconds,
        )
        self.rate_limiter = rate_limiter or Budget(settings.gemini_requests_per_minute)
        self.daily_budget: DailyTokenBudget = daily_budget or InMemoryDailyBudget(
            settings.gemini_daily_token_limit
        )
        self.usage = UsageStats(model=self.model)

    @property
    def configured(self) -> bool:
        """True when Gemini can serve requests via an injected backend or API key."""
        if not self.enabled:
            return False
        if self._backend is not None:
            return True
        return (
            self.ledger is not None
            and self.settings.gemini_free_tier_verified
            and self.settings.gemini_configured
            and self.model == "gemini-2.5-flash"
        )

    def _ensure_backend(self) -> GeminiBackend:
        if not self.configured:
            raise LLMError("Gemini API is not configured.")
        if self._backend is None:
            assert self.settings.gemini_api_key is not None
            self._backend = OfficialGeminiBackend(
                self.settings.gemini_api_key.get_secret_value().strip()
            )
        return self._backend

    def daily_usage(self) -> int | None:
        """Return unknown instead of zero when the budget store is unavailable."""
        if self.ledger is None:
            return self.daily_budget.used()
        try:
            return self.ledger.today()
        except Exception:
            return None

    def public_status(self) -> dict[str, Any]:
        """Minimal public status payload without telemetry or spend counters."""
        return {
            "configured": self.configured,
            "model": self.model if self.configured else None,
        }

    def status(self) -> dict[str, Any]:
        """Return safe, credential-free operator telemetry."""
        return {
            "provider": "gemini",
            "configured": self.configured,
            "enabled": self.enabled,
            "model": self.model,
            "cache_entries": len(self.cache),
            "requests_per_minute": self.settings.gemini_requests_per_minute,
            "daily_token_limit": self.daily_budget.limit,
            "daily_tokens_used": self.daily_usage(),
            "usage": self.usage.model_dump(),
        }

    async def _invoke_with_retry(
        self,
        *,
        contents: Any,
        system_instruction: str,
        response_schema: type[BaseModel] | None,
        tools: Sequence[dict[str, Any]] | None,
        run_usage: UsageStats,
        max_run_tokens: int,
    ) -> TurnResult:
        if not self.enabled:
            raise LLMError("Gemini integration is disabled by kill switch.")
        if run_usage.total_tokens >= max_run_tokens:
            raise LLMRateLimitError("Per-run Gemini token budget exceeded.")
        # Rough conservative projection before invoking the provider.
        projected = max(
            1,
            min(
                self.settings.gemini_max_output_tokens,
                max(0, max_run_tokens - run_usage.total_tokens),
            ),
        )
        if self.ledger is None and not self.daily_budget.check(
            projected_tokens=projected
        ):
            raise LLMRateLimitError("Daily Gemini token budget exceeded.")
        backend = self._ensure_backend()
        # An ambiguous timeout can consume the entire run. Do not retry it
        # against a fresh reservation on the durable provider path.
        attempts = 1 if self.ledger else self.settings.gemini_max_retries + 1
        last_error: Exception | None = None

        for attempt in range(attempts):
            wait = self.rate_limiter.retry_after()
            if wait:
                raise LLMRateLimitError(
                    f"Gemini rate limit reached. Retry after {wait}s."
                )
            # Reserve the remaining run allowance, never just expected output.
            reservation = None
            used = None
            remaining = (
                min(max_run_tokens, self.settings.gemini_max_run_tokens)
                - run_usage.total_tokens
            )
            output_limit = self.settings.gemini_max_output_tokens
            if self.ledger is not None:
                # Conservative byte envelope for text, function definitions and
                # schema. Include framing overhead and never truncate JSON.
                from pydantic_core import to_json

                try:
                    payload = to_json(
                        [
                            contents,
                            system_instruction,
                            tools,
                            response_schema.model_json_schema()
                            if response_schema
                            else None,
                        ],
                        exclude_none=True,
                    )
                except (ValueError, TypeError):
                    raise LLMRateLimitError("Unable to bound AI context.") from None
                output_limit = min(output_limit, remaining - len(payload) - 512)
                if output_limit < 128:
                    raise LLMRateLimitError("Context exceeds remaining allowance.")
                try:
                    reservation = await asyncio.to_thread(
                        self.ledger.reserve, remaining
                    )
                except Exception:
                    raise LLMRateLimitError("AI quota storage unavailable.") from None
                if not reservation:
                    raise LLMRateLimitError(
                        "AI is paused or its allowance is exhausted."
                    )
            started = perf_counter()
            try:
                async with asyncio.timeout(self.settings.gemini_timeout_seconds):
                    turn = await backend.generate(
                        model=self.model,
                        contents=contents,
                        system_instruction=system_instruction,
                        temperature=self.settings.gemini_temperature,
                        max_output_tokens=output_limit,
                        response_schema=response_schema,
                        tools=tools,
                    )
                elapsed = round((perf_counter() - started) * 1000)
                used = turn.prompt_tokens + turn.output_tokens
                if self.ledger is None:
                    self.daily_budget.record(used)
                elif used > remaining or used <= 0:
                    raise LLMRateLimitError(
                        "Unable to confirm usage within the reserved budget."
                    )
                run_usage.record(
                    model=self.model,
                    prompt_tokens=turn.prompt_tokens,
                    output_tokens=turn.output_tokens,
                    cached_tokens=turn.cached_tokens,
                    latency_ms=elapsed,
                )
                self.usage.record(
                    model=self.model,
                    prompt_tokens=turn.prompt_tokens,
                    output_tokens=turn.output_tokens,
                    cached_tokens=turn.cached_tokens,
                    latency_ms=elapsed,
                )
                logger.info(
                    "gemini_call model=%s prompt=%d output=%d cached=%d latency_ms=%d",
                    self.model,
                    turn.prompt_tokens,
                    turn.output_tokens,
                    turn.cached_tokens,
                    elapsed,
                )
                return turn
            except TimeoutError as exc:
                last_error = exc
                run_usage.failures += 1
                self.usage.failures += 1
                if attempt + 1 >= attempts:
                    raise LLMTimeoutError("Gemini request timed out.") from None
            except LLMError:
                raise
            except Exception as exc:
                last_error = exc
                run_usage.failures += 1
                self.usage.failures += 1
                if not _is_retryable(exc) or attempt + 1 >= attempts:
                    # Never leak SDK messages that could echo credentials or prompts.
                    logger.warning(
                        "gemini_failure model=%s type=%s",
                        self.model,
                        type(exc).__name__,
                    )
                    raise LLMError(
                        f"Gemini request failed ({type(exc).__name__})."
                    ) from None
            finally:
                if self.ledger is not None and reservation:
                    try:
                        await asyncio.to_thread(self.ledger.finish, reservation, used)
                    except Exception:
                        raise LLMRateLimitError(
                            "AI quota settlement unavailable."
                        ) from None
            run_usage.retries += 1
            self.usage.retries += 1
            backoff = min(4.0, (0.35 * (2**attempt)) + random.uniform(0.0, 0.2))
            await asyncio.sleep(backoff)

        raise LLMError(
            f"Gemini request failed ({type(last_error).__name__ if last_error else 'unknown'})."
        )

    async def generate_structured(
        self,
        *,
        prompt: str,
        system_instruction: str,
        schema: type[T],
        usage: UsageStats | None = None,
        use_cache: bool = True,
        max_run_tokens: int | None = None,
    ) -> T:
        """Generate and strictly validate a Pydantic-typed JSON response."""
        run_usage = usage if usage is not None else UsageStats(model=self.model)
        token_budget = max_run_tokens or self.settings.gemini_max_run_tokens
        cache_key = build_cache_key(
            model=self.model,
            system_instruction=system_instruction,
            payload=prompt,
            schema_name=schema.__name__,
            temperature=self.settings.gemini_temperature,
        )
        if use_cache:
            cached = self.cache.get(cache_key)
            if cached is not None:
                try:
                    parsed = schema.model_validate_json(cached)
                    run_usage.record(model=self.model, cached=True)
                    self.usage.record(model=self.model, cached=True)
                    return parsed
                except ValidationError:
                    pass

        turn = await self._invoke_with_retry(
            contents=prompt,
            system_instruction=system_instruction,
            response_schema=schema,
            tools=None,
            run_usage=run_usage,
            max_run_tokens=token_budget,
        )
        raw = turn.text.strip()
        if not raw or len(raw) > 65536:
            raise LLMValidationError("Gemini returned empty or oversized JSON output.")
        try:
            validated = schema.model_validate_json(raw)
        except ValidationError as exc:
            raise LLMValidationError(
                f"Gemini output failed {schema.__name__} schema validation."
            ) from exc
        if use_cache:
            self.cache.set(cache_key, validated.model_dump_json())
        return validated

    async def generate_turn(
        self,
        *,
        contents: Any,
        system_instruction: str,
        tools: Sequence[dict[str, Any]] | None = None,
        usage: UsageStats | None = None,
        max_run_tokens: int | None = None,
    ) -> TurnResult:
        """Execute one controlled model turn with optional read-only tool declarations."""
        run_usage = usage if usage is not None else UsageStats(model=self.model)
        token_budget = max_run_tokens or self.settings.gemini_max_run_tokens
        return await self._invoke_with_retry(
            contents=contents,
            system_instruction=system_instruction,
            response_schema=None,
            tools=tools,
            run_usage=run_usage,
            max_run_tokens=token_budget,
        )


def build_model_content(turn: TurnResult) -> Any:
    """Construct the model turn object preserving SDK metadata when present."""
    if turn.raw_content is not None:
        return turn.raw_content
    parts: list[dict[str, Any]] = []
    if turn.text:
        parts.append({"text": turn.text})
    for call in turn.function_calls:
        parts.append({"function_call": {"name": call.name, "args": call.args}})
    return {"role": "model", "parts": parts}


def build_function_response_content(responses: list[tuple[str, dict[str, Any]]]) -> Any:
    """Build a Gemini function-response turn safely using SDK types when installed."""
    try:
        from google.genai import types

        return types.Content(
            role="user",
            parts=[
                types.Part.from_function_response(name=name, response=payload)
                for name, payload in responses
            ],
        )
    except ImportError:
        return {
            "role": "user",
            "parts": [
                {"function_response": {"name": name, "response": payload}}
                for name, payload in responses
            ],
        }


class _RuleSelection(BaseModel):
    rules: list[str]


class GeminiSuggestionProvider:
    """Adapter connecting Gemini to AgentReady's existing LLMProvider protocol."""

    def __init__(self, client: GeminiClient) -> None:
        self._client = client

    async def suggest(self, evidence: tuple[Evidence, ...]) -> str:
        """Rank up to three failing rubric rule IDs from aggregate evidence only."""
        nonce = make_nonce()
        payload = [
            {"rule": item.rule, "observation": item.observation} for item in evidence
        ]
        prompt = (
            "Select up to 3 failing rule IDs from the provided audit evidence, "
            "ordered from highest agent-readiness impact to lowest.\n"
            "Return only exact rule IDs present in the evidence.\n"
            + wrap_untrusted_data("rule_evidence", payload, nonce=nonce)
        )
        result = await self._client.generate_structured(
            prompt=prompt,
            system_instruction=(
                UNTRUSTED_POLICY_HEADER
                + " You prioritize remediation rules for AI-agent readiness."
            ),
            schema=_RuleSelection,
        )
        allowed = {item.rule for item in evidence}
        cleaned = [scrub_secrets(rule) for rule in result.rules if rule in allowed][:3]
        return json.dumps(cleaned)
