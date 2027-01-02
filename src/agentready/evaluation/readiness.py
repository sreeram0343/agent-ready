"""Version 2 site evaluation. Unknown measurements never contribute points."""

from collections.abc import Callable
from time import perf_counter
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from agentready.analyzer.crawler import CrawlReport
from agentready.analyzer.parser import Page
from agentready.evaluation.retrieval import (
    PURPOSES,
    Trial,
    classify,
    compare_prices,
    first_support,
    restricted,
    retrieve,
    sample,
    task_plan,
    tokens,
)

State = Literal["PASS", "FAIL", "PARTIAL", "UNKNOWN", "NOT_APPLICABLE"]


class Measurement(BaseModel):
    category: str
    state: State
    evidence: str
    paths: list[str] = Field(default_factory=list)
    fraction: float | None = None


class Evaluation(BaseModel):
    version: str = "2.2"
    classification: str
    purpose: str
    architecture: str
    signals: list[str]
    sampled: list[str]
    checks: list[Measurement]
    trials: list[Trial]
    limitations: list[str]
    score: float | None
    coverage: float
    task_success: float | None
    task_coverage: float | None = None
    latency_ms: int | None = None
    rejected_candidates: int = 0
    model_tokens: int = 0
    provider_cost_usd: float = 0


def path(page: Page) -> str:
    return urlsplit(page.url).path


def evaluate(
    result: CrawlReport, progress: Callable[[str], None] | None = None
) -> Evaluation:
    """Sample, classify, execute, verify and measure without sharing raw answers."""
    start = perf_counter()
    pages = sample(result.pages, result.sample_limit)
    interstitials = {p.url for p in result.pages if restricted(p)}
    usable = [p for p in pages if p.url not in interstitials and p.passages]
    kind, signals = classify(usable)
    purpose, core = PURPOSES["commerce" if kind == "marketplace" else kind]
    if progress:
        progress("classified")
    all_trials: list[Trial] = []
    plan = task_plan(kind, usable) if usable else ()
    for task in plan:
        trial = retrieve(task, usable)
        trial.baseline_rank = first_support(task, usable)
        all_trials.append(trial)
        if progress:
            progress("task_checked")

    def outcomes(items: list[Trial]) -> list[bool]:
        # A failed search is measurable only when the reference found support.
        return [
            t.status == "verified"
            for t in items
            if t.status == "verified" or t.baseline_rank is not None
        ]

    # Additional tasks inform the trace and rates, never the core rubric.
    trials = all_trials[: len(core)]
    measured = outcomes(trials)
    all_measured = outcomes(all_trials)
    # Comparing previously observed prices is supplemental evidence. An extra
    # trial generated only when it succeeded would inflate both success rates.
    for trial in trials:
        if trial.task == "price" and trial.status == "verified" and len(usable) > 1:
            comparison = compare_prices(usable)
            if comparison:
                trial.comparison = comparison.comparison
    checks: list[Measurement] = []
    limitations = list(result.warnings)
    if kind == "unknown":
        limitations.append("purpose_uncertain")
    if not measured:
        limitations.append("no_observable_task_target")
    if result.stop_reason != "frontier_exhausted":
        limitations.append(result.stop_reason)
    if len(pages) < len(result.pages):
        limitations.append("representative_sample")
    if len(usable) < len(pages):
        limitations.append("empty_or_restricted_pages")
    if interstitials:
        limitations.append("suspected_access_screen")
    if len(all_trials) > len(all_measured):
        limitations.append("some_tasks_lack_verifiable_targets")
    if result.failed:
        limitations.append("inaccessible_pages")

    def observe(
        category: str,
        ok: int,
        total: int,
        unit: str,
        affected: list[str],
        *,
        applicable: bool = True,
    ) -> None:
        ratio = ok / total if total else None
        state: State = (
            ("UNKNOWN" if applicable else "NOT_APPLICABLE")
            if ratio is None
            else "PASS"
            if ratio == 1
            else "FAIL"
            if ratio == 0
            else "PARTIAL"
        )
        checks.append(
            Measurement(
                category=category,
                state=state,
                evidence=f"{ok}/{total} {unit}" if total else unit,
                paths=affected[:20],
                fraction=ratio,
            )
        )

    def test(
        category: str,
        subset: list[Page],
        predicate: Callable[[Page], bool],
        unit: str,
        optional: bool = False,
    ) -> None:
        misses = [path(p) for p in subset if not predicate(p)]
        observe(
            category,
            len(subset) - len(misses),
            len(subset),
            unit,
            misses,
            applicable=not optional or bool(subset),
        )

    aliases = sum(item.outcome == "redirected" for item in result.urls)
    observed = result.attempted - aliases - len(interstitials)
    access_unit = "page attempts parsed" if observed else "No pages parsed"
    if interstitials:
        access_unit += f" · {len(interstitials)} suspected access screens excluded"
    observe(
        "crawl_access",
        result.succeeded - len(interstitials),
        observed,
        access_unit,
        [item.path for item in result.urls if item.outcome == "failed"]
        + [path(p) for p in result.pages if p.url in interstitials],
    )
    test(
        "semantic_html",
        usable,
        lambda p: (
            p.semantic_elements.get("main") == 1
            and sum(h.level == 1 and bool(h.text) for h in p.headings) == 1
        ),
        "pages with one main and one H1",
    )
    test(
        "machine_readability",
        usable,
        lambda p: bool(p.language and p.title),
        "pages with language and title",
    )
    test(
        "metadata_relevance",
        [p for p in usable if tokens(" ".join(p.passages))],
        lambda p: bool(
            tokens((p.title or "") + " " + (p.description or ""))
            & tokens(" ".join(p.passages))
        ),
        "pages sharing a metadata term with body text",
    )
    test(
        "content_extraction",
        [
            p
            for p in pages
            if p.url not in interstitials and (p.passages or not p.scripted)
        ],
        lambda p: bool(p.passages),
        "pages with extractable text",
    )
    test(
        "accessibility",
        [p for p in usable if p.images or p.control_count],
        lambda p: not p.unnamed_controls and all(im.alt is not None for im in p.images),
        "pages with alt attributes and labeled controls",
        True,
    )
    test(
        "structured_data",
        [p for p in usable if p.jsonld_blocks],
        lambda p: (
            len(p.structured_data) == p.jsonld_blocks
            and all(
                isinstance(item, (dict, list)) and bool(item)
                for item in p.structured_data
            )
        ),
        "pages with parseable nonempty JSON-LD objects or lists",
        True,
    )
    linked = [
        p
        for p in usable
        if any(
            urlsplit(link.url)[:2] == urlsplit(p.url)[:2] and link.url != p.url
            for link in p.links
        )
    ]
    test(
        "internal_navigation",
        linked,
        lambda p: any(
            link.text.strip()
            and link.url != p.url
            and urlsplit(link.url)[:2] == urlsplit(p.url)[:2]
            for link in p.links
        ),
        "pages with a named internal route",
        True,
    )
    test(
        "citation_readiness",
        usable
        if kind in {"news", "blog", "documentation", "government", "education"}
        else [],
        lambda p: bool(
            p.canonical_url and p.title and (kind not in {"news", "blog"} or p.dates)
        ),
        "pages with title, canonical and time for articles",
        True,
    )
    rendered = [p for p in usable if p.static_chars is not None]
    scripted = [p for p in pages if p.scripted]
    dependent = [p for p in rendered if not p.static_chars and p.passages]
    architecture = (
        "client_rendered"
        if dependent
        else "hybrid"
        if rendered
        else "scripts_present"
        if scripted
        else "static_html"
        if pages
        else "unknown"
    )
    if len(scripted) > len(rendered):
        limitations.append("javascript_not_fully_measured")
    if rendered:
        limitations.append("offline_script_replay")
    observe(
        "static_availability",
        len(rendered) - len(dependent),
        len(rendered),
        "rendered pages with initial text",
        [path(p) for p in dependent],
        applicable=bool(scripted),
    )
    browser = result.browser_outcome
    observe(
        "browser_navigation",
        int(browser == "success"),
        int(
            browser
            in {
                "success",
                "missing_link",
                "ambiguous_link",
                "wrong_destination",
                "missing_heading",
            }
        ),
        browser,
        [],
        applicable=bool(linked),
    )
    # A missing reference prevents a fair success/failure decision. Show a
    # partial observation, but leave the category out of the site score.
    if len(measured) < len(trials):
        checks.append(
            Measurement(
                category="retrieval",
                state="PARTIAL" if measured else "UNKNOWN",
                evidence=(
                    f"{sum(measured)}/{len(trials)} tasks verified · "
                    f"{len(measured)}/{len(trials)} had observable targets"
                ),
                paths=list(dict.fromkeys(p for t in trials for p in t.inspected))[:20],
            )
        )
    else:
        observe(
            "retrieval",
            sum(measured),
            len(measured),
            "tasks verified against observed sources"
            if measured
            else "No usable task evidence",
            [p for t in trials if t.status != "verified" for p in t.inspected],
        )
    # Optional conventions are observational, never a bonus for implementing them.
    for name in ("api", "mcp"):
        advertised = [path(p) for p in pages if name in p.advertised]
        checks.append(
            Measurement(
                category=name + "_advertisement",
                state="NOT_APPLICABLE",
                evidence=f"{len(advertised)} sampled pages with a matching link relation or path, endpoints untested",
                paths=advertised,
            )
        )
    checks.append(
        Measurement(category="llms.txt", state="NOT_APPLICABLE", evidence=result.llms)
    )
    if progress:
        progress("verified")
    eligible = [c for c in checks if c.state != "NOT_APPLICABLE"]
    values = [c.fraction for c in eligible if c.fraction is not None]
    enough = (
        kind != "unknown"
        and bool(measured)
        and any(sum(map(len, p.passages)) >= 40 for p in usable)
        and len(values) >= 4
    )
    if not enough:
        limitations.append("insufficient_evidence")
    return Evaluation(
        classification=kind,
        purpose=purpose,
        signals=signals,
        architecture=architecture,
        sampled=[path(p) for p in pages],
        checks=checks,
        trials=all_trials,
        limitations=limitations,
        score=round(100 * sum(values) / len(values), 2) if enough else None,
        coverage=round(100 * len(values) / len(eligible), 2),
        task_coverage=round(100 * len(all_measured) / len(all_trials), 2)
        if all_trials
        else None,
        task_success=round(
            100 * sum(t.status == "verified" for t in all_trials) / len(all_trials), 2
        )
        if all_measured
        else None,
        latency_ms=round((perf_counter() - start) * 1000),
        rejected_candidates=sum(t.rejected for t in all_trials),
    )
