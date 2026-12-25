"""Controlled, read-only AgentReady tools exposed to Gemini function calling."""

from collections.abc import Callable
from time import perf_counter
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationError

from agentready.analyzer.crawler import CrawlReport
from agentready.analyzer.parser import Page
from agentready.evaluation.retrieval import (
    PURPOSES,
    first_support,
    restricted,
    retrieve,
)

if TYPE_CHECKING:
    from agentready.api import Report
from agentready.llm.security import (
    InjectionSignal,
    detect_prompt_injection,
    make_nonce,
    sanitize_untrusted_text,
    scrub_secrets,
    truncate_text,
    wrap_untrusted_data,
)

ALLOWED_TASKS = (
    "product",
    "price",
    "availability",
    "install",
    "project",
    "skills",
    "course",
    "admission",
    "feature",
    "date",
    "service",
    "industry",
    "heading",
)

CHECK_GUIDANCE: dict[str, str] = {
    "crawl_access": "Inspect HTTP errors, redirects, robots.txt denials, and access challenges.",
    "semantic_html": "Provide exactly one <main> landmark and one descriptive non-empty <h1>.",
    "machine_readability": 'Declare <html lang="..."> and a descriptive non-empty <title>.',
    "metadata_relevance": "Ensure <title> and meta description share meaningful terms with body text.",
    "content_extraction": "Render essential readable text in semantic HTML rather than hidden or empty shells.",
    "accessibility": "Add descriptive alt text (or empty alt for decorative images) and label all controls.",
    "structured_data": "Fix malformed JSON-LD blocks and ensure each block is a non-empty object or list.",
    "internal_navigation": "Use descriptive anchor text on same-origin links instead of blank or generic labels.",
    "citation_readiness": "Include canonical URL, title, and <time> publication dates for articles.",
    "static_availability": "Expose primary content in the initial server HTML before client JavaScript runs.",
    "browser_navigation": "Verify accessible link names, destination URLs, and heading hierarchy in Chromium.",
    "retrieval": "Link key facts from relevant entry pages with explicit HTML label-value relationships.",
}

RULE_GUIDANCE: dict[str, str] = {
    "title": "Add a concise, unique <title> describing the page topic.",
    "description": 'Add a <meta name="description"> summarizing the page for search and agent indexing.',
    "canonical": 'Declare a valid <link rel="canonical"> pointing to the preferred URL.',
    "links": 'Provide crawlable <a href="..."> links with clear, descriptive anchor text.',
    "main": "Wrap primary page content in a single <main> landmark.",
    "h1": "Provide exactly one non-empty <h1> matching the page's primary topic.",
    "language": 'Set the lang attribute on the root <html> element (for example lang="en").',
    "heading_order": "Maintain sequential heading levels without skipping from H1 to H3 or H2 to H4.",
    "alt": 'Provide concise alt text for informative images or alt="" for decorative images.',
}

CheckStateFilter = Literal["PASS", "FAIL", "PARTIAL", "UNKNOWN", "NOT_APPLICABLE"]


class EmptyArgs(BaseModel, extra="forbid"):
    """Arguments for parameterless read-only tools."""


class CheckListArgs(BaseModel, extra="forbid"):
    state: CheckStateFilter | None = None


class PageListArgs(BaseModel, extra="forbid"):
    limit: int = Field(default=20, ge=1, le=50)


class PagePathArgs(BaseModel, extra="forbid"):
    path: str = Field(min_length=1, max_length=512)


class RetrievalTaskArgs(BaseModel, extra="forbid"):
    task: Literal[
        "product",
        "price",
        "availability",
        "install",
        "project",
        "skills",
        "course",
        "admission",
        "feature",
        "date",
        "service",
        "industry",
        "heading",
    ]
    budget: int = Field(default=5, ge=1, le=10)


class GuidanceArgs(BaseModel, extra="forbid"):
    identifier: str = Field(min_length=1, max_length=64)


class ToolCallRecord(BaseModel):
    """Auditable record of one validated tool invocation inside the agent loop."""

    step: int
    tool: str
    arguments: dict[str, Any]
    status: Literal["ok", "rejected", "error"]
    elapsed_ms: float
    summary: str


class ToolSpec:
    """Metadata and execution handler for one allowlisted read-only tool."""

    def __init__(
        self,
        *,
        name: str,
        description: str,
        parameters: dict[str, Any],
        args_model: type[BaseModel],
        handler: Callable[[BaseModel, "AuditToolContext"], dict[str, Any]],
    ) -> None:
        self.name = name
        self.description = description
        self.parameters = parameters
        self.args_model = args_model
        self.handler = handler

    def declaration(self) -> dict[str, Any]:
        """Return a Gemini-compatible function declaration dictionary."""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


class AuditToolContext:
    """Read-only workspace exposing verified AgentReady scan evidence to tools."""

    def __init__(
        self,
        report: "Report",
        *,
        target: str = "",
        crawl_report: CrawlReport | None = None,
        nonce: str | None = None,
    ) -> None:
        self.report = report
        self.target = scrub_secrets(target)
        self.crawl_report = crawl_report
        self.nonce = nonce or make_nonce()
        self.injection_signals: list[InjectionSignal] = []
        self.executed_trials: dict[str, dict[str, Any]] = {}
        self._pages_by_path: dict[str, Page] = {}
        if crawl_report is not None:
            for page in crawl_report.pages:
                path = urlsplit(page.url).path or "/"
                self._pages_by_path[path] = page
        self._scan_existing_signals()

    def _scan_existing_signals(self) -> None:
        """Flag prompt-injection markers in any live crawled page content."""
        if self.crawl_report is None:
            return
        seen: set[tuple[str, str]] = set()
        for page in self.crawl_report.pages:
            path = urlsplit(page.url).path or "/"
            samples = [
                ("title", page.title or ""),
                ("description", page.description or ""),
                *(("heading", h.text) for h in page.headings[:20]),
                *(("passage", p) for p in page.passages[:40]),
            ]
            for field, text in samples:
                for signal in detect_prompt_injection(text, source=f"{path}:{field}"):
                    key = (signal.source, signal.rule)
                    if key not in seen:
                        seen.add(key)
                        self.injection_signals.append(signal)

    @property
    def valid_paths(self) -> set[str]:
        """All verified paths present in the scanned report or crawl snapshot."""
        paths = {p.path for p in self.report.pages}
        paths.update(item.path for item in self.report.urls)
        paths.update(self._pages_by_path)
        if self.report.evaluation is not None:
            paths.update(self.report.evaluation.sampled)
            for check in self.report.evaluation.checks:
                paths.update(check.paths)
            for trial in self.report.evaluation.trials:
                paths.update(trial.inspected)
                if trial.path:
                    paths.add(trial.path)
        return paths

    @property
    def valid_rules(self) -> set[str]:
        """All deterministic scoring rule IDs observed in this report."""
        rules = set(RULE_GUIDANCE)
        for page in self.report.pages:
            for finding in page.score.findings:
                rules.add(finding.rule)
        return rules

    @property
    def valid_categories(self) -> set[str]:
        """All deterministic evaluation categories observed in this report."""
        categories = set(CHECK_GUIDANCE)
        if self.report.evaluation is not None:
            categories.update(c.category for c in self.report.evaluation.checks)
        return categories

    @property
    def valid_tasks(self) -> set[str]:
        """All known retrieval task names."""
        tasks: set[str] = set(ALLOWED_TASKS)
        if self.report.evaluation is not None:
            tasks.update(t.task for t in self.report.evaluation.trials)
        return tasks

    def record_signals(self, text: str, *, source: str) -> None:
        """Record newly detected injection patterns during tool inspection."""
        existing = {(s.source, s.rule) for s in self.injection_signals}
        for signal in detect_prompt_injection(text, source=source):
            key = (signal.source, signal.rule)
            if key not in existing:
                existing.add(key)
                self.injection_signals.append(signal)


def _get_scan_overview(_: BaseModel, ctx: AuditToolContext) -> dict[str, Any]:
    evaluation = ctx.report.evaluation
    payload: dict[str, Any] = {
        "target": ctx.target or None,
        "deterministic_site_score": ctx.report.site_score,
        "score_read_only": True,
        "attempted": ctx.report.attempted,
        "succeeded": ctx.report.succeeded,
        "failed": ctx.report.failed,
        "blocked": ctx.report.blocked,
        "duplicates": ctx.report.duplicates,
        "discovered": ctx.report.discovered,
        "skipped": ctx.report.skipped,
        "stop_reason": ctx.report.stop_reason,
        "warnings": ctx.report.warnings[:20],
        "live_page_evidence_available": ctx.crawl_report is not None,
        "injection_signal_count": len(ctx.injection_signals),
    }
    if evaluation is not None:
        payload.update(
            {
                "evaluation_version": evaluation.version,
                "classification": evaluation.classification,
                "purpose": evaluation.purpose,
                "architecture": evaluation.architecture,
                "coverage": evaluation.coverage,
                "task_success": evaluation.task_success,
                "task_coverage": evaluation.task_coverage,
                "limitations": evaluation.limitations[:20],
                "signals": evaluation.signals[:12],
                "sampled_paths": evaluation.sampled[:20],
                "available_tasks": list(
                    PURPOSES.get(
                        "commerce"
                        if evaluation.classification == "marketplace"
                        else evaluation.classification,
                        ("Undetermined", ("heading",)),
                    )[1]
                ),
            }
        )
    return payload


def _list_evaluation_checks(args: BaseModel, ctx: AuditToolContext) -> dict[str, Any]:
    assert isinstance(args, CheckListArgs)
    evaluation = ctx.report.evaluation
    if evaluation is None:
        return {"checks": [], "note": "No site-level evaluation available."}
    checks = [
        {
            "category": check.category,
            "state": check.state,
            "evidence": check.evidence,
            "fraction": check.fraction,
            "paths": check.paths[:15],
        }
        for check in evaluation.checks
        if args.state is None or check.state == args.state
    ]
    return {"count": len(checks), "checks": checks}


def _list_page_summaries(args: BaseModel, ctx: AuditToolContext) -> dict[str, Any]:
    assert isinstance(args, PageListArgs)
    pages = [
        {
            "path": page.path,
            "overall": page.score.overall,
            "discoverability": page.score.discoverability,
            "semantics": page.score.semantics,
            "failed_rules": [f.rule for f in page.score.findings if not f.passed],
        }
        for page in ctx.report.pages[: args.limit]
    ]
    return {
        "total_pages": len(ctx.report.pages),
        "returned": len(pages),
        "pages": pages,
    }


def _get_page_findings(args: BaseModel, ctx: AuditToolContext) -> dict[str, Any]:
    assert isinstance(args, PagePathArgs)
    normalized = args.path.partition("?")[0].strip()
    page = next((p for p in ctx.report.pages if p.path == normalized), None)
    if page is None:
        return {
            "found": False,
            "path": normalized,
            "error": "Path not present in scanned report.",
        }
    return {
        "found": True,
        "path": page.path,
        "overall": page.score.overall,
        "discoverability": page.score.discoverability,
        "semantics": page.score.semantics,
        "findings": [
            {
                "rule": f.rule,
                "category": f.category,
                "passed": f.passed,
                "evidence": f.evidence,
                "recommendation": f.recommendation,
            }
            for f in page.score.findings
        ],
    }


def _list_retrieval_trials(_: BaseModel, ctx: AuditToolContext) -> dict[str, Any]:
    evaluation = ctx.report.evaluation
    trials = []
    if evaluation is not None:
        for trial in evaluation.trials:
            trials.append(
                {
                    "task": trial.task,
                    "status": trial.status,
                    "path": trial.path,
                    "passage": trial.passage,
                    "inspected": trial.inspected,
                    "rejected": trial.rejected,
                    "baseline_rank": trial.baseline_rank,
                    "supported_value": trial.supported_value,
                    "comparison": trial.comparison,
                }
            )
    return {
        "count": len(trials),
        "trials": trials,
        "executed_in_session": list(ctx.executed_trials.values()),
    }


def _inspect_page_evidence(args: BaseModel, ctx: AuditToolContext) -> dict[str, Any]:
    assert isinstance(args, PagePathArgs)
    normalized = args.path.partition("?")[0].strip()
    if ctx.crawl_report is None:
        return {
            "available": False,
            "reason": "Live crawled page snapshots are unavailable for stored reports.",
        }
    page = ctx._pages_by_path.get(normalized)
    if page is None:
        return {
            "available": False,
            "path": normalized,
            "reason": "Path not present in live crawl snapshot.",
        }
    untrusted_snapshot = {
        "title": sanitize_untrusted_text(
            page.title or "", max_chars=200, nonce=ctx.nonce
        ),
        "description": sanitize_untrusted_text(
            page.description or "", max_chars=300, nonce=ctx.nonce
        ),
        "language": sanitize_untrusted_text(
            page.language or "", max_chars=32, nonce=ctx.nonce
        ),
        "canonical_url": sanitize_untrusted_text(
            page.canonical_url or "", max_chars=256, nonce=ctx.nonce
        ),
        "headings": [
            {
                "level": h.level,
                "text": sanitize_untrusted_text(h.text, max_chars=160, nonce=ctx.nonce),
            }
            for h in page.headings[:25]
        ],
        "links": [
            {
                "path": urlsplit(link.url).path or "/",
                "same_origin": urlsplit(link.url)[:2] == urlsplit(page.url)[:2],
                "text": sanitize_untrusted_text(
                    link.text, max_chars=100, nonce=ctx.nonce
                ),
            }
            for link in page.links[:30]
        ],
        "images_total": len(page.images),
        "images_missing_alt": sum(img.alt is None for img in page.images),
        "forms_count": len(page.forms),
        "buttons_count": len(page.buttons),
        "unnamed_controls": page.unnamed_controls,
        "control_count": page.control_count,
        "semantic_elements": page.semantic_elements,
        "jsonld_blocks": page.jsonld_blocks,
        "structured_data_count": len(page.structured_data),
        "scripted": page.scripted,
        "static_chars": page.static_chars,
        "passages": [
            sanitize_untrusted_text(p, max_chars=240, nonce=ctx.nonce)
            for p in page.passages[:20]
        ],
    }
    return {
        "available": True,
        "path": normalized,
        "untrusted_payload": wrap_untrusted_data(
            f"page:{normalized}", untrusted_snapshot, nonce=ctx.nonce
        ),
    }


def _run_retrieval_task(args: BaseModel, ctx: AuditToolContext) -> dict[str, Any]:
    assert isinstance(args, RetrievalTaskArgs)
    if ctx.crawl_report is None:
        return {
            "executed": False,
            "reason": "Live crawled pages are required to execute deterministic retrieval.",
        }
    usable = [p for p in ctx.crawl_report.pages if not restricted(p) and p.passages]
    if not usable:
        return {
            "executed": False,
            "reason": "No usable non-restricted pages with extractable passages.",
        }
    trial = retrieve(args.task, usable, budget=args.budget)
    trial.baseline_rank = first_support(args.task, usable)
    record = {
        "task": trial.task,
        "status": trial.status,
        "path": trial.path,
        "passage": trial.passage,
        "inspected": trial.inspected,
        "rejected": trial.rejected,
        "baseline_rank": trial.baseline_rank,
        "supported_value": trial.supported_value,
        "verified_by_deterministic_tool": True,
    }
    ctx.executed_trials[args.task] = record
    return {"executed": True, "trial": record}


def _get_rubric_guidance(args: BaseModel, ctx: AuditToolContext) -> dict[str, Any]:
    assert isinstance(args, GuidanceArgs)
    key = args.identifier.strip().lower()
    if key in RULE_GUIDANCE:
        return {
            "found": True,
            "type": "rule",
            "identifier": key,
            "guidance": RULE_GUIDANCE[key],
        }
    if key in CHECK_GUIDANCE:
        return {
            "found": True,
            "type": "category",
            "identifier": key,
            "guidance": CHECK_GUIDANCE[key],
        }
    return {
        "found": False,
        "identifier": key,
        "available_rules": sorted(RULE_GUIDANCE),
        "available_categories": sorted(CHECK_GUIDANCE),
    }


def build_tool_registry(*, include_live_tools: bool = True) -> dict[str, ToolSpec]:
    """Create the strict allowlist of read-only AgentReady tools."""
    specs = [
        ToolSpec(
            name="get_scan_overview",
            description=(
                "Return read-only overview of the website audit: deterministic site_score, "
                "classification, purpose, architecture, coverage, limitations, and crawl counts."
            ),
            parameters={"type": "object", "properties": {}},
            args_model=EmptyArgs,
            handler=_get_scan_overview,
        ),
        ToolSpec(
            name="list_evaluation_checks",
            description=(
                "List deterministic site-level evaluation checks (PASS, FAIL, PARTIAL, "
                "UNKNOWN, NOT_APPLICABLE) with evidence and affected paths."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "state": {
                        "type": "string",
                        "enum": [
                            "PASS",
                            "FAIL",
                            "PARTIAL",
                            "UNKNOWN",
                            "NOT_APPLICABLE",
                        ],
                        "description": "Optional filter by check state.",
                    }
                },
            },
            args_model=CheckListArgs,
            handler=_list_evaluation_checks,
        ),
        ToolSpec(
            name="list_page_summaries",
            description="List scanned pages with deterministic overall, discoverability, and semantics scores plus failed rules.",
            parameters={
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of pages to return (1-50).",
                    }
                },
            },
            args_model=PageListArgs,
            handler=_list_page_summaries,
        ),
        ToolSpec(
            name="get_page_findings",
            description="Inspect all deterministic Scorecard findings for one scanned page path.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Exact normalized page path from the scan, e.g. '/' or '/pricing'.",
                    }
                },
                "required": ["path"],
            },
            args_model=PagePathArgs,
            handler=_get_page_findings,
        ),
        ToolSpec(
            name="list_retrieval_trials",
            description="Return deterministic read-only retrieval task trials and verification outcomes.",
            parameters={"type": "object", "properties": {}},
            args_model=EmptyArgs,
            handler=_list_retrieval_trials,
        ),
        ToolSpec(
            name="get_rubric_guidance",
            description="Look up AgentReady's deterministic remediation guidance for a rule or check category.",
            parameters={
                "type": "object",
                "properties": {
                    "identifier": {
                        "type": "string",
                        "description": "Rule ID (e.g. 'main', 'alt') or category (e.g. 'accessibility').",
                    }
                },
                "required": ["identifier"],
            },
            args_model=GuidanceArgs,
            handler=_get_rubric_guidance,
        ),
    ]
    if include_live_tools:
        specs.extend(
            [
                ToolSpec(
                    name="inspect_page_evidence",
                    description=(
                        "Inspect sanitized, untrusted crawled evidence for one page path "
                        "(title, description, headings, links, images, forms, landmarks, passages)."
                    ),
                    parameters={
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "description": "Exact scanned page path to inspect.",
                            }
                        },
                        "required": ["path"],
                    },
                    args_model=PagePathArgs,
                    handler=_inspect_page_evidence,
                ),
                ToolSpec(
                    name="run_retrieval_task",
                    description=(
                        "Run AgentReady's independent deterministic retrieval and verification "
                        "engine for a specific task against live crawled snapshots."
                    ),
                    parameters={
                        "type": "object",
                        "properties": {
                            "task": {
                                "type": "string",
                                "enum": list(ALLOWED_TASKS),
                                "description": "Read-only retrieval task to execute and verify.",
                            },
                            "budget": {
                                "type": "integer",
                                "description": "Maximum number of pages to inspect (1-10).",
                            },
                        },
                        "required": ["task"],
                    },
                    args_model=RetrievalTaskArgs,
                    handler=_run_retrieval_task,
                ),
            ]
        )
    return {spec.name: spec for spec in specs}


def execute_tool(
    registry: dict[str, ToolSpec],
    ctx: AuditToolContext,
    *,
    step: int,
    name: str,
    raw_args: dict[str, Any] | None,
) -> tuple[dict[str, Any], ToolCallRecord]:
    """Validate and execute one allowlisted tool call safely."""
    started = perf_counter()
    safe_args = dict(raw_args) if isinstance(raw_args, dict) else {}
    spec = registry.get(name)
    if spec is None:
        record = ToolCallRecord(
            step=step,
            tool=truncate_text(scrub_secrets(name), 64),
            arguments={},
            status="rejected",
            elapsed_ms=round((perf_counter() - started) * 1000, 3),
            summary="Tool is not in the read-only allowlist.",
        )
        return {"error": record.summary}, record
    try:
        validated = spec.args_model.model_validate(safe_args)
    except ValidationError:
        record = ToolCallRecord(
            step=step,
            tool=name,
            arguments={},
            status="rejected",
            elapsed_ms=round((perf_counter() - started) * 1000, 3),
            summary="Invalid tool arguments.",
        )
        return {"error": record.summary}, record
    try:
        output = spec.handler(validated, ctx)
        elapsed = round((perf_counter() - started) * 1000, 3)
        record = ToolCallRecord(
            step=step,
            tool=name,
            arguments=validated.model_dump(exclude_none=True),
            status="ok",
            elapsed_ms=elapsed,
            summary="Executed deterministically.",
        )
        return output, record
    except Exception:
        elapsed = round((perf_counter() - started) * 1000, 3)
        record = ToolCallRecord(
            step=step,
            tool=name,
            arguments=validated.model_dump(exclude_none=True),
            status="error",
            elapsed_ms=elapsed,
            summary="Tool execution failed safely.",
        )
        return {"error": record.summary}, record
