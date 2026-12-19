"""Compare constrained recommendation selection against the static rubric."""

import asyncio
import json
from collections.abc import Mapping
from typing import Protocol

from pydantic import BaseModel, Field, TypeAdapter

from agentready.analyzer.parser import parse_html
from agentready.analyzer.scoring import Scorecard, score_page
from agentready.evaluation.navigation import ORIGIN


class Evidence(BaseModel, frozen=True):
    """Only counts and rule identifiers cross the provider boundary."""

    rule: str
    observation: str


class LLMProvider(Protocol):
    """Adapters return a JSON array of proposed rule IDs, highest priority first."""

    async def suggest(self, evidence: tuple[Evidence, ...]) -> str: ...


class OfflineFake:
    """Simulate a provider that prefers navigation fixes and selects at most three."""

    async def suggest(self, evidence: tuple[Evidence, ...]) -> str:
        priority = (
            "links",
            "h1",
            "main",
            "title",
            "alt",
            "language",
            "heading_order",
            "description",
            "canonical",
        )
        available = {item.rule for item in evidence}
        return json.dumps([rule for rule in priority if rule in available][:3])


class Suggestion(BaseModel):
    rule: str
    action: str


class Comparison(BaseModel):
    baseline: list[str]
    suggestions: list[Suggestion] = Field(default_factory=list)
    rejected: int = 0
    provider_error: bool = False


class Evaluation(BaseModel):
    pages: list[Comparison]
    precision: float | None
    recall: float | None
    first_choice_agreement: float | None
    provider_errors: int


_RULES = TypeAdapter(list[str])


async def compare(
    card: Scorecard, provider: LLMProvider, *, timeout: float = 5
) -> Comparison:
    """Evaluate selection only. Render trusted remediation text from the rubric."""
    failures = {f.rule: f for f in card.findings if not f.passed}
    result = Comparison(baseline=list(failures))
    if not failures:
        return result
    # Sort inputs so the provider cannot simply copy the baseline priority.
    evidence = tuple(
        Evidence(rule=key, observation=failures[key].evidence)
        for key in sorted(failures)
    )
    try:
        async with asyncio.timeout(timeout):
            raw = await provider.suggest(evidence)
        if not isinstance(raw, str) or len(raw) > 4096:
            raise ValueError("Invalid provider output.")
        choices = _RULES.validate_json(raw, strict=True)
    except Exception:
        # External adapters may raise SDK-specific errors with sensitive details.
        # Preserve the baseline and count the failure without echoing the payload.
        result.provider_error = True
        return result

    seen: set[str] = set()
    for key in choices:
        if key not in failures or key in seen:
            result.rejected += 1
            continue
        seen.add(key)
        result.suggestions.append(
            Suggestion(rule=key, action=failures[key].recommendation or "")
        )
    return result


async def evaluate_suggestions(
    pages: Mapping[str, str], provider: LLMProvider
) -> Evaluation:
    """Micro-average across snapshots. Undefined denominators are reported as null."""
    trials = []
    for path, html in pages.items():
        page = parse_html(html.encode(), ORIGIN + path, "utf-8")
        trials.append(await compare(score_page(page), provider))
    accepted = sum(len(t.suggestions) for t in trials)
    proposed = accepted + sum(t.rejected for t in trials)
    expected = sum(len(t.baseline) for t in trials)
    eligible = [t for t in trials if t.baseline]
    matches = sum(
        bool(t.suggestions) and t.suggestions[0].rule == t.baseline[0] for t in eligible
    )
    return Evaluation(
        pages=trials,
        precision=accepted / proposed if proposed else None,
        recall=accepted / expected if expected else None,
        first_choice_agreement=matches / len(eligible) if eligible else None,
        provider_errors=sum(t.provider_error for t in trials),
    )
