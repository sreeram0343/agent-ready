"""Controlled Gemini agentic audit workflow with independent grounding checks."""

from time import perf_counter
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from agentready.analyzer.crawler import CrawlReport
from agentready.core.exceptions import LLMError

if TYPE_CHECKING:
    from agentready.api import Report
from agentready.core.logger import get_logger
from agentready.llm.client import (
    GeminiClient,
    build_function_response_content,
    build_model_content,
)
from agentready.llm.pricing import UsageStats
from agentready.llm.security import (
    UNTRUSTED_POLICY_HEADER,
    InjectionSignal,
    scrub_secrets,
    truncate_text,
    wrap_untrusted_data,
)
from agentready.llm.tools import (
    CHECK_GUIDANCE,
    RULE_GUIDANCE,
    AuditToolContext,
    ToolCallRecord,
    build_tool_registry,
    execute_tool,
)

logger = get_logger(__name__)

IssueArea = Literal[
    "discoverability",
    "semantics",
    "accessibility",
    "metadata",
    "content_extraction",
    "navigation",
    "retrieval",
    "structured_data",
    "crawl_access",
    "security",
]
Severity = Literal["high", "medium", "low"]
ReadinessTier = Literal["high", "moderate", "limited", "insufficient_evidence"]


class AuditIssue(BaseModel):
    """One verified issue affecting how AI agents discover or understand the site."""

    severity: Severity
    area: IssueArea
    title: str = Field(min_length=1, max_length=160)
    evidence: str = Field(min_length=1, max_length=400)
    rule_or_check: str | None = Field(default=None, max_length=64)
    affected_paths: list[str] = Field(default_factory=list)


class ActionRecommendation(BaseModel):
    """Actionable engineering fix grounded in observed audit evidence."""

    priority: Severity
    title: str = Field(min_length=1, max_length=160)
    action: str = Field(min_length=1, max_length=400)
    rationale: str = Field(min_length=1, max_length=320)
    impact: str = Field(min_length=1, max_length=240)
    effort: Severity
    rule_or_check: str | None = Field(default=None, max_length=64)
    affected_paths: list[str] = Field(default_factory=list)


class SimulationStep(BaseModel):
    """One step simulating an AI agent navigating and retrieving site information."""

    step: int = Field(ge=1, le=20)
    action: str = Field(min_length=1, max_length=200)
    target_path: str | None = Field(default=None, max_length=512)
    outcome: Literal["succeeded", "blocked", "ambiguous", "partial", "not_observed"]
    reasoning: str = Field(min_length=1, max_length=320)


class TaskAssessment(BaseModel):
    """Evaluation of one read-only agent task and its verified evidence support."""

    task: str = Field(min_length=1, max_length=64)
    status: str = Field(min_length=1, max_length=64)
    answer_accuracy_note: str = Field(min_length=1, max_length=300)
    evidence_path: str | None = Field(default=None, max_length=512)
    readiness_note: str = Field(min_length=1, max_length=240)


class GeminiAuditPayload(BaseModel):
    """Strict schema requested from Gemini after the tool-calling loop."""

    summary: str = Field(min_length=1, max_length=800)
    site_purpose_assessment: str = Field(min_length=1, max_length=500)
    readiness_verdict: ReadinessTier
    readiness_rationale: str = Field(min_length=1, max_length=400)
    issues: list[AuditIssue] = Field(default_factory=list)
    recommendations: list[ActionRecommendation] = Field(default_factory=list)
    navigation_simulation: list[SimulationStep] = Field(default_factory=list)
    task_assessments: list[TaskAssessment] = Field(default_factory=list)


class GroundednessReport(BaseModel):
    """Independent verification summary rejecting unsupported model claims."""

    verified_items: int = 0
    rejected_items: int = 0
    rejected_paths: list[str] = Field(default_factory=list)
    rejected_rules: list[str] = Field(default_factory=list)
    score: float | None = None
    score_integrity_preserved: bool = True


class AgenticAuditResult(BaseModel):
    """Final response combining Gemini reasoning with deterministic verification."""

    provider: Literal["gemini", "fallback"]
    model: str
    deterministic_score: float | None
    score_read_only: bool = True
    summary: str
    site_purpose_assessment: str
    readiness_verdict: ReadinessTier
    readiness_rationale: str
    issues: list[AuditIssue] = Field(default_factory=list)
    recommendations: list[ActionRecommendation] = Field(default_factory=list)
    navigation_simulation: list[SimulationStep] = Field(default_factory=list)
    task_assessments: list[TaskAssessment] = Field(default_factory=list)
    injection_signals: list[InjectionSignal] = Field(default_factory=list)
    groundedness: GroundednessReport
    tool_trace: list[ToolCallRecord] = Field(default_factory=list)
    usage: UsageStats
    warnings: list[str] = Field(default_factory=list)
    fallback_reason: str | None = None
    elapsed_ms: int = 0


_AGENT_SYSTEM_INSTRUCTION = (
    f"{UNTRUSTED_POLICY_HEADER}\n"
    "You are AgentReady's senior AI-readiness evaluation engine. "
    "Use the provided read-only tools to inspect verified crawl results, "
    "deterministic checks, page scorecards, retrieval trials, and (when available) "
    "live page evidence and retrieval tasks. Plan multi-step tool calls before "
    "concluding. Cite only exact paths, rule IDs, check categories, and task names "
    "observed in tool outputs."
)

_SYNTHESIS_SYSTEM_INSTRUCTION = (
    f"{UNTRUSTED_POLICY_HEADER}\n"
    "Synthesize an evidence-grounded AI agent readiness report as strict JSON "
    "matching the requested schema. Include ONLY paths, rule_or_check identifiers, "
    "and task names that appeared verbatim in the verified tool evidence. "
    "Separate qualitative readiness judgment from AgentReady's deterministic site_score. "
    "Never invent URLs, scores, findings, or passed checks."
)


def _clean_text(value: str, limit: int) -> str:
    return truncate_text(scrub_secrets(value), limit)


def _verify_ref(ref: str | None, valid_refs: set[str]) -> tuple[str | None, bool]:
    if not ref:
        return None, True
    key = ref.strip().lower()
    if key in valid_refs:
        return key, True
    return None, False


def verify_audit_grounding(
    payload: GeminiAuditPayload, ctx: AuditToolContext
) -> tuple[GeminiAuditPayload, GroundednessReport]:
    """Independently filter out fabricated paths, rules, tasks and score overrides."""
    valid_paths = ctx.valid_paths
    valid_refs = {r.lower() for r in ctx.valid_rules | ctx.valid_categories}
    valid_tasks = {t.lower() for t in ctx.valid_tasks}
    known_trials: dict[str, dict[str, Any]] = {}
    if ctx.report.evaluation is not None:
        for trial in ctx.report.evaluation.trials:
            known_trials[trial.task.lower()] = {
                "status": trial.status,
                "path": trial.path,
            }
    for task_name, record in ctx.executed_trials.items():
        known_trials[task_name.lower()] = {
            "status": str(record["status"]),
            "path": record.get("path"),
        }

    verified = 0
    rejected = 0
    rejected_paths: list[str] = []
    rejected_rules: list[str] = []

    def filter_paths(paths: list[str]) -> list[str]:
        kept: list[str] = []
        for raw in paths:
            normalized = raw.partition("?")[0].strip()
            if normalized in valid_paths:
                if normalized not in kept:
                    kept.append(normalized)
            else:
                if normalized and normalized not in rejected_paths:
                    rejected_paths.append(normalized)
        return kept

    kept_issues: list[AuditIssue] = []
    for issue in payload.issues[:20]:
        paths = filter_paths(issue.affected_paths)
        ref, ref_ok = _verify_ref(issue.rule_or_check, valid_refs)
        if not ref_ok and issue.rule_or_check:
            rejected_rules.append(issue.rule_or_check)
        # Drop claims that reference neither a verified rule/check nor a real path.
        if (issue.rule_or_check and not ref_ok and not paths) or (
            not ref and not paths
        ):
            rejected += 1
            continue
        verified += 1
        kept_issues.append(
            AuditIssue(
                severity=issue.severity,
                area=issue.area,
                title=_clean_text(issue.title, 160),
                evidence=_clean_text(issue.evidence, 400),
                rule_or_check=ref,
                affected_paths=paths[:15],
            )
        )

    kept_recs: list[ActionRecommendation] = []
    for rec in payload.recommendations[:20]:
        paths = filter_paths(rec.affected_paths)
        ref, ref_ok = _verify_ref(rec.rule_or_check, valid_refs)
        if not ref_ok and rec.rule_or_check:
            rejected_rules.append(rec.rule_or_check)
        if (rec.rule_or_check and not ref_ok and not paths) or (not ref and not paths):
            rejected += 1
            continue
        verified += 1
        kept_recs.append(
            ActionRecommendation(
                priority=rec.priority,
                title=_clean_text(rec.title, 160),
                action=_clean_text(rec.action, 400),
                rationale=_clean_text(rec.rationale, 320),
                impact=_clean_text(rec.impact, 240),
                effort=rec.effort,
                rule_or_check=ref,
                affected_paths=paths[:15],
            )
        )

    kept_steps: list[SimulationStep] = []
    for step in payload.navigation_simulation[:15]:
        target_path: str | None = None
        if step.target_path:
            normalized = step.target_path.partition("?")[0].strip()
            if normalized in valid_paths:
                target_path = normalized
            else:
                if normalized not in rejected_paths:
                    rejected_paths.append(normalized)
                rejected += 1
                continue
        verified += 1
        kept_steps.append(
            SimulationStep(
                step=len(kept_steps) + 1,
                action=_clean_text(step.action, 200),
                target_path=target_path,
                outcome=step.outcome,
                reasoning=_clean_text(step.reasoning, 320),
            )
        )

    kept_tasks: list[TaskAssessment] = []
    for task_item in payload.task_assessments[:15]:
        task_key = task_item.task.strip().lower()
        if task_key not in valid_tasks:
            rejected += 1
            continue
        evidence_path: str | None = None
        if task_item.evidence_path:
            normalized = task_item.evidence_path.partition("?")[0].strip()
            if normalized in valid_paths:
                evidence_path = normalized
            else:
                if normalized not in rejected_paths:
                    rejected_paths.append(normalized)
        # Never let the LLM overwrite a deterministically verified trial status.
        actual = known_trials.get(task_key)
        status = actual["status"] if actual else _clean_text(task_item.status, 64)
        if actual and actual.get("path"):
            evidence_path = str(actual["path"])
        verified += 1
        kept_tasks.append(
            TaskAssessment(
                task=task_key,
                status=status,
                answer_accuracy_note=_clean_text(task_item.answer_accuracy_note, 300),
                evidence_path=evidence_path,
                readiness_note=_clean_text(task_item.readiness_note, 240),
            )
        )

    total = verified + rejected
    cleaned = GeminiAuditPayload(
        summary=_clean_text(payload.summary, 800),
        site_purpose_assessment=_clean_text(payload.site_purpose_assessment, 500),
        readiness_verdict=payload.readiness_verdict,
        readiness_rationale=_clean_text(payload.readiness_rationale, 400),
        issues=kept_issues,
        recommendations=kept_recs,
        navigation_simulation=kept_steps,
        task_assessments=kept_tasks,
    )
    grounding = GroundednessReport(
        verified_items=verified,
        rejected_items=rejected,
        rejected_paths=rejected_paths[:20],
        rejected_rules=list(dict.fromkeys(rejected_rules))[:20],
        score=round(verified / total, 3) if total else None,
        score_integrity_preserved=True,
    )
    return cleaned, grounding


def build_fallback_audit(
    ctx: AuditToolContext,
    *,
    reason: str,
    model: str = "deterministic-fallback",
    usage: UsageStats | None = None,
    tool_trace: list[ToolCallRecord] | None = None,
    elapsed_ms: int = 0,
) -> AgenticAuditResult:
    """Produce an honest, verified report using only deterministic AgentReady data."""
    evaluation = ctx.report.evaluation
    issues: list[AuditIssue] = []
    recs: list[ActionRecommendation] = []
    steps: list[SimulationStep] = []
    tasks: list[TaskAssessment] = []

    area_map: dict[str, IssueArea] = {
        "crawl_access": "crawl_access",
        "semantic_html": "semantics",
        "machine_readability": "metadata",
        "metadata_relevance": "metadata",
        "content_extraction": "content_extraction",
        "accessibility": "accessibility",
        "structured_data": "structured_data",
        "internal_navigation": "navigation",
        "citation_readiness": "discoverability",
        "static_availability": "content_extraction",
        "browser_navigation": "navigation",
        "retrieval": "retrieval",
    }

    if evaluation is not None:
        for check in evaluation.checks:
            if check.state in {"FAIL", "PARTIAL"}:
                severity: Severity = "high" if check.state == "FAIL" else "medium"
                guidance = CHECK_GUIDANCE.get(
                    check.category, "Inspect the failing check evidence and remediate."
                )
                issues.append(
                    AuditIssue(
                        severity=severity,
                        area=area_map.get(check.category, "discoverability"),
                        title=f"{check.category.replace('_', ' ').title()} ({check.state})",
                        evidence=_clean_text(check.evidence, 400),
                        rule_or_check=check.category,
                        affected_paths=check.paths[:10],
                    )
                )
                recs.append(
                    ActionRecommendation(
                        priority=severity,
                        title=f"Improve {check.category.replace('_', ' ')}",
                        action=guidance,
                        rationale=f"Deterministic check reported {check.state}: {check.evidence}.",
                        impact="Improves reliable discovery, parsing, or task verification for AI agents.",
                        effort="medium",
                        rule_or_check=check.category,
                        affected_paths=check.paths[:10],
                    )
                )
        for trial in evaluation.trials:
            outcome: Literal[
                "succeeded", "blocked", "ambiguous", "partial", "not_observed"
            ] = (
                "succeeded"
                if trial.status == "verified"
                else "partial"
                if trial.status in {"unverified", "budget_exhausted"}
                else "not_observed"
            )
            steps.append(
                SimulationStep(
                    step=len(steps) + 1,
                    action=f"Attempt read-only '{trial.task}' retrieval across sampled snapshots.",
                    target_path=trial.path
                    or (trial.inspected[0] if trial.inspected else None),
                    outcome=outcome,
                    reasoning=(
                        f"Status '{trial.status}' after inspecting {len(trial.inspected)} page(s)"
                        + (
                            f"; {trial.rejected} candidate(s) rejected."
                            if trial.rejected
                            else "."
                        )
                    ),
                )
            )
            tasks.append(
                TaskAssessment(
                    task=trial.task,
                    status=trial.status,
                    answer_accuracy_note=(
                        "Source passage verified deterministically against observed HTML."
                        if trial.status == "verified"
                        else "Answer could not be independently verified from observed evidence."
                    ),
                    evidence_path=trial.path,
                    readiness_note=(
                        "Information is extractable by automated agents."
                        if trial.status == "verified"
                        else "Expose clearer labels and links so agents can locate this fact."
                    ),
                )
            )

    # Group page-level rubric failures if no site-level recommendations were added.
    grouped_rules: dict[str, list[str]] = {}
    for page in ctx.report.pages:
        for finding in page.score.findings:
            if not finding.passed:
                grouped_rules.setdefault(finding.rule, []).append(page.path)
    for rule, paths in sorted(
        grouped_rules.items(), key=lambda item: len(item[1]), reverse=True
    ):
        if len(recs) >= 8:
            break
        priority: Severity = (
            "high" if rule in {"main", "h1", "links", "alt"} else "medium"
        )
        recs.append(
            ActionRecommendation(
                priority=priority,
                title=f"Fix '{rule}' rule across {len(paths)} page(s)",
                action=RULE_GUIDANCE.get(rule, f"Resolve '{rule}' rubric finding."),
                rationale=f"Deterministic page scorecard flagged '{rule}' on {len(paths)} page(s).",
                impact="Raises semantic clarity and discoverability for automated parsers.",
                effort="low",
                rule_or_check=rule,
                affected_paths=paths[:10],
            )
        )

    score = ctx.report.site_score
    if score is None:
        verdict: ReadinessTier = "insufficient_evidence"
        rationale = "Deterministic site score was withheld due to insufficient measured evidence."
    elif score >= 80:
        verdict = "high"
        rationale = (
            f"Deterministic readiness score is {score}/100 across measured checks."
        )
    elif score >= 55:
        verdict = "moderate"
        rationale = f"Deterministic readiness score is {score}/100 with targeted gaps remaining."
    else:
        verdict = "limited"
        rationale = f"Deterministic readiness score is {score}/100 with substantial extraction or structural gaps."

    classification = evaluation.classification if evaluation else "unknown"
    purpose = evaluation.purpose if evaluation else "Undetermined"
    architecture = evaluation.architecture if evaluation else "unknown"
    summary = (
        f"Deterministic fallback analysis for {classification} site ({architecture}). "
        f"Analyzed {len(ctx.report.pages)} page(s); site score is "
        f"{'withheld' if score is None else f'{score}/100'}. "
        f"{len(issues)} site-level issue(s) and {len(recs)} recommendation(s) derived from verified evidence."
    )
    verified_total = len(issues) + len(recs) + len(steps) + len(tasks)
    return AgenticAuditResult(
        provider="fallback",
        model=model,
        deterministic_score=score,
        summary=_clean_text(summary, 800),
        site_purpose_assessment=_clean_text(
            f"Classified as {classification} ({purpose}) with {architecture} rendering.",
            500,
        ),
        readiness_verdict=verdict,
        readiness_rationale=rationale,
        issues=issues[:20],
        recommendations=recs[:20],
        navigation_simulation=steps[:15],
        task_assessments=tasks[:15],
        injection_signals=ctx.injection_signals[:20],
        groundedness=GroundednessReport(
            verified_items=verified_total,
            rejected_items=0,
            score=1.0 if verified_total else None,
            score_integrity_preserved=True,
        ),
        tool_trace=tool_trace or [],
        usage=usage or UsageStats(model=model),
        warnings=[f"Fallback active: {reason}"],
        fallback_reason=reason,
        elapsed_ms=elapsed_ms,
    )


async def run_agentic_audit(
    report: "Report",
    client: GeminiClient,
    *,
    target: str = "",
    crawl_report: CrawlReport | None = None,
    max_steps: int | None = None,
) -> AgenticAuditResult:
    """Run Gemini's controlled tool-calling loop and verify all output against evidence."""
    started = perf_counter()
    ctx = AuditToolContext(report, target=target, crawl_report=crawl_report)
    if not client.configured:
        return build_fallback_audit(
            ctx,
            reason="Gemini API key not configured or integration disabled.",
            elapsed_ms=round((perf_counter() - started) * 1000),
        )

    registry = build_tool_registry(include_live_tools=crawl_report is not None)
    declarations = [spec.declaration() for spec in registry.values()]
    step_limit = max_steps or client.settings.gemini_max_tool_steps
    run_usage = UsageStats(model=client.model)
    tool_trace: list[ToolCallRecord] = []
    evidence_log: list[dict[str, Any]] = []
    warnings: list[str] = []

    seed_prompt = (
        "Perform a thorough AI-agent readiness audit for this website scan.\n"
        "Steps:\n"
        "1. Call get_scan_overview and list_evaluation_checks to inspect deterministic measurements.\n"
        "2. Call list_page_summaries and inspect failing pages with get_page_findings.\n"
        "3. Call list_retrieval_trials (and run_retrieval_task / inspect_page_evidence if available) "
        "to evaluate navigation, extraction, accessibility, metadata, and task completion.\n"
        "4. Stop calling tools once you have sufficient verified evidence and summarize your findings.\n"
        + wrap_untrusted_data(
            "scan_seed",
            {
                "target": ctx.target or None,
                "pages_scored": len(report.pages),
                "deterministic_site_score": report.site_score,
                "live_pages_available": crawl_report is not None,
            },
            nonce=ctx.nonce,
        )
    )
    contents: list[Any] = [seed_prompt]

    try:
        for step in range(1, step_limit + 1):
            turn = await client.generate_turn(
                contents=contents,
                system_instruction=_AGENT_SYSTEM_INSTRUCTION,
                tools=declarations,
                usage=run_usage,
            )
            if not turn.function_calls:
                break
            contents.append(build_model_content(turn))
            responses: list[tuple[str, dict[str, Any]]] = []
            for call in turn.function_calls[:6]:
                output, record = execute_tool(
                    registry,
                    ctx,
                    step=step,
                    name=call.name,
                    raw_args=call.args,
                )
                tool_trace.append(record)
                run_usage.tool_calls += 1
                client.usage.tool_calls += 1
                evidence_log.append(
                    {
                        "tool": record.tool,
                        "status": record.status,
                        "arguments": record.arguments,
                        "result": output,
                    }
                )
                responses.append((call.name, output))
            contents.append(build_function_response_content(responses))
        else:
            warnings.append("tool_step_limit_reached")

        # Guarantee at least baseline overview evidence exists even if Gemini skipped tools.
        if not evidence_log:
            overview, record = execute_tool(
                registry, ctx, step=0, name="get_scan_overview", raw_args={}
            )
            tool_trace.append(record)
            evidence_log.append(
                {"tool": record.tool, "status": record.status, "result": overview}
            )

        # P3-4: pass only compact, deduplicated structured evidence at synthesis time
        # instead of repeating the full multi-turn conversation history quadratically.
        compact_evidence: list[dict[str, Any]] = []
        seen_tools: set[tuple[str, str]] = set()
        for entry in evidence_log[-12:]:
            sig = (str(entry.get("tool", "")), str(entry.get("arguments", {})))
            if sig in seen_tools:
                continue
            seen_tools.add(sig)
            compact_evidence.append(entry)

        synthesis_prompt = (
            "Using ONLY the verified tool outputs below, produce the structured "
            "AI-agent readiness audit JSON. Never fabricate paths, rules, checks, "
            "or task names. Do not override deterministic_site_score.\n"
            + wrap_untrusted_data(
                "verified_tool_evidence",
                {
                    "deterministic_site_score": report.site_score,
                    "valid_paths": sorted(ctx.valid_paths)[:40],
                    "valid_rules": sorted(ctx.valid_rules),
                    "valid_categories": sorted(ctx.valid_categories),
                    "evidence": compact_evidence,
                },
                nonce=ctx.nonce,
            )
        )
        raw_payload = await client.generate_structured(
            prompt=synthesis_prompt,
            system_instruction=_SYNTHESIS_SYSTEM_INSTRUCTION,
            schema=GeminiAuditPayload,
            usage=run_usage,
        )
        verified_payload, grounding = verify_audit_grounding(raw_payload, ctx)
        if grounding.rejected_items:
            warnings.append(
                f"Rejected {grounding.rejected_items} ungrounded claim(s) during verification."
            )
        if ctx.injection_signals:
            warnings.append(
                f"Detected {len(ctx.injection_signals)} suspected prompt-injection marker(s) in site content."
            )
        return AgenticAuditResult(
            provider="gemini",
            model=client.model,
            deterministic_score=report.site_score,
            summary=verified_payload.summary,
            site_purpose_assessment=verified_payload.site_purpose_assessment,
            readiness_verdict=verified_payload.readiness_verdict,
            readiness_rationale=verified_payload.readiness_rationale,
            issues=verified_payload.issues,
            recommendations=verified_payload.recommendations,
            navigation_simulation=verified_payload.navigation_simulation,
            task_assessments=verified_payload.task_assessments,
            injection_signals=ctx.injection_signals[:20],
            groundedness=grounding,
            tool_trace=tool_trace,
            usage=run_usage,
            warnings=warnings,
            elapsed_ms=round((perf_counter() - started) * 1000),
        )
    except LLMError as exc:
        logger.warning("agentic_audit_fallback reason=%s", type(exc).__name__)
        return build_fallback_audit(
            ctx,
            reason=str(exc),
            model=client.model,
            usage=run_usage,
            tool_trace=tool_trace,
            elapsed_ms=round((perf_counter() - started) * 1000),
        )
