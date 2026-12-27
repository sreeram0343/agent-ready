"""Grounded fix generator drafting llms.txt, JSON-LD and meta-tag snippets."""

import json
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from agentready.core.exceptions import LLMError
from agentready.llm.client import GeminiClient
from agentready.llm.pricing import UsageStats
from agentready.llm.security import (
    UNTRUSTED_POLICY_HEADER,
    make_nonce,
    scrub_secrets,
    truncate_text,
    wrap_untrusted_data,
)

if TYPE_CHECKING:
    from agentready.api import Report

_SCHEMA_TYPES: dict[str, str] = {
    "commerce": "Store",
    "marketplace": "Store",
    "documentation": "TechArticle",
    "portfolio": "Person",
    "education": "EducationalOrganization",
    "saas": "SoftwareApplication",
    "news": "NewsMediaOrganization",
    "blog": "Blog",
    "government": "GovernmentOrganization",
    "corporate": "Organization",
}


class MetaFixSnippet(BaseModel):
    """Suggested missing head metadata tags for one verified page path."""

    path: str
    missing_rules: list[str]
    html: str


class GeneratedFixes(BaseModel):
    """Downloadable, evidence-traced remediation files for one audited site."""

    provider: Literal["gemini", "fallback"]
    model: str
    target: str
    llms_txt: str
    jsonld: dict[str, object]
    meta_snippets: list[MetaFixSnippet] = Field(default_factory=list)
    source_paths: list[str] = Field(default_factory=list)
    rejected_paths: list[str] = Field(default_factory=list)
    usage: UsageStats
    fallback_reason: str | None = None


class _GeminiFixesPayload(BaseModel):
    site_name: str = Field(min_length=1, max_length=120)
    site_summary: str = Field(min_length=1, max_length=300)
    page_descriptions: dict[str, str] = Field(default_factory=dict)


def _origin_name(target: str) -> str:
    host = urlsplit(target).hostname or "Site"
    return host.removeprefix("www.")


def _deterministic_fixes(
    report: "Report",
    *,
    target: str,
    model: str = "deterministic-fallback",
    reason: str | None = None,
    usage: UsageStats | None = None,
) -> GeneratedFixes:
    safe_target = scrub_secrets(target).partition("?")[0].rstrip("/") + "/"
    name = _origin_name(safe_target)
    evaluation = report.evaluation
    classification = evaluation.classification if evaluation else "unknown"
    purpose = evaluation.purpose if evaluation else "Website content"
    schema_type = _SCHEMA_TYPES.get(classification, "WebSite")

    valid_paths = [p.path for p in report.pages[:25]]
    llms_lines = [
        f"# {name}",
        "",
        f"> {purpose}. Generated from verified AgentReady scan evidence.",
        "",
        "## Discovered pages",
    ]
    for path in valid_paths[:15]:
        label = path.strip("/") or "Home"
        llms_lines.append(f"- [{label}]({safe_target.rstrip('/')}{path})")
    llms_txt = "\n".join(llms_lines) + "\n"

    jsonld: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": schema_type,
        "name": name,
        "url": safe_target,
        "description": purpose,
    }

    snippets: list[MetaFixSnippet] = []
    for page in report.pages[:20]:
        missing = [
            f.rule
            for f in page.score.findings
            if not f.passed and f.rule in {"title", "description", "canonical"}
        ]
        if not missing:
            continue
        label = page.path.strip("/").replace("-", " ").title() or name
        lines: list[str] = []
        if "title" in missing:
            lines.append(f"<title>{label} · {name}</title>")
        if "description" in missing:
            lines.append(
                f'<meta name="description" content="{label} on {name} — {purpose}.">'
            )
        if "canonical" in missing:
            lines.append(
                f'<link rel="canonical" href="{safe_target.rstrip("/")}{page.path}">'
            )
        snippets.append(
            MetaFixSnippet(path=page.path, missing_rules=missing, html="\n".join(lines))
        )

    return GeneratedFixes(
        provider="fallback",
        model=model,
        target=safe_target,
        llms_txt=llms_txt,
        jsonld=jsonld,
        meta_snippets=snippets,
        source_paths=valid_paths,
        usage=usage or UsageStats(model=model),
        fallback_reason=reason,
    )


async def generate_fixes(
    report: "Report",
    client: GeminiClient,
    *,
    target: str,
) -> GeneratedFixes:
    """Draft grounded llms.txt, JSON-LD and meta-tag snippets using Gemini or fallback."""
    if not client.configured:
        return _deterministic_fixes(
            report,
            target=target,
            reason="Gemini API key not configured or integration disabled.",
        )
    safe_target = scrub_secrets(target).partition("?")[0].rstrip("/") + "/"
    valid_paths = {p.path for p in report.pages}
    evaluation = report.evaluation
    nonce = make_nonce()
    usage = UsageStats(model=client.model)
    summary_input = {
        "target": safe_target,
        "classification": evaluation.classification if evaluation else "unknown",
        "purpose": evaluation.purpose if evaluation else "Undetermined",
        "pages": [
            {
                "path": p.path,
                "failed_rules": [f.rule for f in p.score.findings if not f.passed],
            }
            for p in report.pages[:20]
        ],
    }
    prompt = (
        "Draft concise, accurate site name, one-sentence summary, and per-path "
        "meta descriptions using ONLY the scanned paths below. Do not invent paths.\n"
        + wrap_untrusted_data("scan_fix_context", summary_input, nonce=nonce)
    )
    try:
        draft = await client.generate_structured(
            prompt=prompt,
            system_instruction=(
                UNTRUSTED_POLICY_HEADER
                + " Draft factual remediation metadata grounded strictly in observed paths."
            ),
            schema=_GeminiFixesPayload,
            usage=usage,
        )
    except LLMError as exc:
        return _deterministic_fixes(
            report,
            target=target,
            model=client.model,
            reason=str(exc),
            usage=usage,
        )

    site_name = truncate_text(scrub_secrets(draft.site_name), 120)
    site_summary = truncate_text(scrub_secrets(draft.site_summary), 300)
    classification = evaluation.classification if evaluation else "unknown"
    schema_type = _SCHEMA_TYPES.get(classification, "WebSite")

    rejected: list[str] = []
    verified_descriptions: dict[str, str] = {}
    for raw_path, desc in draft.page_descriptions.items():
        norm = raw_path.partition("?")[0].strip()
        if norm in valid_paths:
            verified_descriptions[norm] = truncate_text(scrub_secrets(desc), 220)
        elif norm:
            rejected.append(norm)

    llms_lines = [
        f"# {site_name}",
        "",
        f"> {site_summary}",
        "",
        "## Discovered pages",
    ]
    for path in sorted(valid_paths)[:20]:
        note = verified_descriptions.get(path)
        label = path.strip("/") or "Home"
        suffix = f": {note}" if note else ""
        llms_lines.append(f"- [{label}]({safe_target.rstrip('/')}{path}){suffix}")

    jsonld: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": schema_type,
        "name": site_name,
        "url": safe_target,
        "description": site_summary,
    }
    snippets: list[MetaFixSnippet] = []
    for page in report.pages[:20]:
        missing = [
            f.rule
            for f in page.score.findings
            if not f.passed and f.rule in {"title", "description", "canonical"}
        ]
        if not missing:
            continue
        label = page.path.strip("/").replace("-", " ").title() or site_name
        desc = verified_descriptions.get(page.path, site_summary)
        lines: list[str] = []
        if "title" in missing:
            lines.append(f"<title>{label} · {site_name}</title>")
        if "description" in missing:
            lines.append(f'<meta name="description" content="{desc}">')
        if "canonical" in missing:
            lines.append(
                f'<link rel="canonical" href="{safe_target.rstrip("/")}{page.path}">'
            )
        snippets.append(
            MetaFixSnippet(path=page.path, missing_rules=missing, html="\n".join(lines))
        )

    # Confirm serialized JSON-LD stays valid before returning.
    json.dumps(jsonld)
    return GeneratedFixes(
        provider="gemini",
        model=client.model,
        target=safe_target,
        llms_txt="\n".join(llms_lines) + "\n",
        jsonld=jsonld,
        meta_snippets=snippets,
        source_paths=sorted(valid_paths)[:25],
        rejected_paths=rejected[:20],
        usage=usage,
    )
