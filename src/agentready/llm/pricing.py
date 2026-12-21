"""Model pricing catalog, token usage accounting and cost estimation."""

from pydantic import BaseModel, Field

# USD per 1,000,000 tokens. Values reflect published standard Gemini API rates
# and can be overridden in code if a deployment uses custom billing tiers.
MODEL_PRICING_PER_MILLION: dict[str, tuple[float, float, float]] = {
    # model prefix: (input_usd, output_usd, cached_input_usd)
    "gemini-2.5-flash-lite": (0.10, 0.40, 0.01),
    "gemini-2.5-flash": (0.30, 2.50, 0.03),
    "gemini-2.5-pro": (1.25, 10.00, 0.125),
    "gemini-2.0-flash-lite": (0.075, 0.30, 0.01875),
    "gemini-2.0-flash": (0.10, 0.40, 0.025),
}

DEFAULT_PRICING = (0.30, 2.50, 0.03)


def lookup_pricing(model: str) -> tuple[float, float, float]:
    """Return (input, output, cached_input) USD rates per million tokens."""
    normalized = model.strip().lower().removeprefix("models/")
    # Match longest prefix first so flash-lite does not fall into flash.
    for prefix in sorted(MODEL_PRICING_PER_MILLION, key=len, reverse=True):
        if normalized.startswith(prefix):
            return MODEL_PRICING_PER_MILLION[prefix]
    return DEFAULT_PRICING


def estimate_cost_usd(
    model: str,
    prompt_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
) -> float:
    """Estimate USD cost for one Gemini call without negative billing artifacts."""
    input_rate, output_rate, cached_rate = lookup_pricing(model)
    cached = max(0, min(cached_tokens, prompt_tokens))
    uncached_input = max(0, prompt_tokens - cached)
    cost = (
        uncached_input * input_rate
        + cached * cached_rate
        + max(0, output_tokens) * output_rate
    ) / 1_000_000
    return round(cost, 8)


class UsageStats(BaseModel):
    """Aggregate token, latency, cache and retry accounting for an LLM workflow."""

    model: str = ""
    requests: int = 0
    cache_hits: int = 0
    retries: int = 0
    failures: int = 0
    prompt_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: int = 0
    tool_calls: int = 0
    metadata: dict[str, int] = Field(default_factory=dict)

    def record(
        self,
        *,
        model: str,
        prompt_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
        latency_ms: int = 0,
        cached: bool = False,
    ) -> None:
        """Accumulate metrics from a single completion or cache hit."""
        self.model = model
        self.latency_ms += max(0, latency_ms)
        if cached:
            self.cache_hits += 1
            return
        self.requests += 1
        prompt = max(0, prompt_tokens)
        output = max(0, output_tokens)
        cache_read = max(0, min(cached_tokens, prompt))
        self.prompt_tokens += prompt
        self.output_tokens += output
        self.cached_tokens += cache_read
        self.total_tokens += prompt + output
        self.estimated_cost_usd = round(
            self.estimated_cost_usd
            + estimate_cost_usd(model, prompt, output, cache_read),
            8,
        )

    def merge(self, other: "UsageStats") -> None:
        """Merge another usage record into this accumulator."""
        if other.model:
            self.model = other.model
        self.requests += other.requests
        self.cache_hits += other.cache_hits
        self.retries += other.retries
        self.failures += other.failures
        self.prompt_tokens += other.prompt_tokens
        self.output_tokens += other.output_tokens
        self.cached_tokens += other.cached_tokens
        self.total_tokens += other.total_tokens
        self.estimated_cost_usd = round(
            self.estimated_cost_usd + other.estimated_cost_usd, 8
        )
        self.latency_ms += other.latency_ms
        self.tool_calls += other.tool_calls
