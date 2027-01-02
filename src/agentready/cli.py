"""Discover a public website the operator has permission to analyze."""

import argparse
import asyncio
import json
import re
import sys
from typing import Any

import httpx
from pydantic import ValidationError

from agentready.analyzer.crawler import CrawlReport, crawl
from agentready.analyzer.fetcher import Fetcher
from agentready.analyzer.scoring import score_page
from agentready.core.config import Settings, get_settings
from agentready.core.exceptions import AgentReadyError
from agentready.core.logger import configure_logging
from agentready.evaluation.readiness import evaluate
from agentready.llm import GeminiClient, run_agentic_audit


async def _scan(
    url: str, settings: Settings, probe: bool = False, data_path: str | None = None
) -> CrawlReport:
    """Keep socket cleanup inside the event loop, including on cancellation."""
    async with Fetcher(settings) as client:
        return await crawl(
            url, client, probe=probe, data_path=data_path, timeout=35 if probe else None
        )


def _safe(value: Any) -> Any:
    """Remove query strings before emitting URLs, including embedded links."""
    if isinstance(value, str):
        value = re.sub(r"(?i)(https?://[^\s?]+)\?\S*", r"\1", value)
        return "".join(c if c.isprintable() else " " for c in value)
    if isinstance(value, list):
        return [_safe(item) for item in value]
    if isinstance(value, dict):
        return {key: _safe(item) for key, item in value.items()}
    return value


def _report(result: CrawlReport) -> dict[str, Any]:
    # JSON-LD may contain arbitrary nested records. Report counts instead.
    data = result.model_dump(exclude={"pages": {"__all__": {"structured_data"}}})
    for item, page in zip(data["pages"], result.pages, strict=True):
        item["structured_data_count"] = len(page.structured_data)
        item["score"] = score_page(page).model_dump()
    scores = [item["score"]["overall"] for item in data["pages"]]
    data["site_score"] = round(sum(scores) / len(scores), 2) if scores else None
    if result.urls:
        evaluation = evaluate(result)
        data["evaluation"] = evaluation.model_dump(mode="json")
        data["site_score"] = evaluation.score
    return _safe(data)


def _display(data: dict[str, Any]) -> None:
    """Summarize each page and retain the detailed evidence in JSON mode."""
    for page in data["pages"]:
        print(page["url"])
        score = page["score"]
        print(
            f"  Score {score['overall']}/100  Discoverability {score['discoverability']}  Semantics {score['semantics']}"
        )
        for finding in score["findings"]:
            if not finding["passed"]:
                print(
                    f"  {finding['rule']} ({finding['evidence']}) {finding['recommendation']}"
                )
        print("  Title", page["title"] or "(missing)")
        print("  Description", page["description"] or "(missing)")
        print("  Language", page["language"] or "(unknown)")
        print("  Canonical", page["canonical_url"] or "(missing)")
        for heading in page["headings"]:
            print(f"  H{heading['level']} {heading['text']}")
        print(
            "  "
            + "  ".join(
                f"{key}={len(page[key])}"
                for key in ("links", "images", "forms", "buttons")
            )
        )
        print(
            "  Landmarks",
            page["semantic_elements"],
            " JSON-LD blocks",
            page["structured_data_count"],
        )
    if data["site_score"] is not None:
        print("Site score", data["site_score"])
    if "evaluation" in data:
        evaluation = data["evaluation"]
        print(
            "Classification",
            evaluation["classification"],
            "Coverage",
            evaluation["coverage"],
            "%",
        )
        if data["site_score"] is None:
            print("Score withheld")
        for trial in evaluation["trials"]:
            print("Task", trial["task"], trial["status"], trial["path"] or "")
        print("Limitations", ", ".join(evaluation["limitations"]) or "none observed")
    if "ai_analysis" in data:
        ai = data["ai_analysis"]
        print(
            f"AI analysis ({ai['provider']} · {ai['model']}) verdict={ai['readiness_verdict']}"
        )
        print(" ", ai["summary"])
        if ai.get("fallback_reason"):
            print("  Fallback reason:", ai["fallback_reason"])
        for rec in ai.get("recommendations", [])[:5]:
            print(f"  [{rec['priority']}] {rec['title']}: {rec['action']}")
    if data.get("interactive_outcome") != "not_requested":
        print("Panel interaction", data["interactive_outcome"])
    if data.get("json_read") != "disabled":
        print("JSON read", data["json_read"])
    print("Crawl stopped:", data["stop_reason"])
    for warning in data["warnings"]:
        print("Warning:", warning)
    for failure in data["failures"]:
        print("Failed", failure["url"], failure["reason"], failure["status"] or "")
    print(
        "Crawl",
        "  ".join(
            f"{key}={value}" for key, value in data.items() if isinstance(value, int)
        ),
    )


def main(argv: list[str] | None = None) -> int:
    """Return success when at least one page was analyzed."""
    parser = argparse.ArgumentParser(prog="agentready", description=__doc__)
    parser.add_argument("url", help="Approved public HTTP(S) URL")
    parser.add_argument("--max-pages", help="Attempt budget (1-100 or unlimited)")
    parser.add_argument("--concurrency", type=int, help="Parallel requests (1-20)")
    parser.add_argument("--json", action="store_true", help="Emit a JSON report")
    parser.add_argument(
        "--ai",
        action="store_true",
        help="Run Gemini agentic reasoning over crawled evidence (falls back safely if unconfigured)",
    )
    parser.add_argument(
        "--probe-panel",
        action="store_true",
        help="Test one local JS panel on a single approved page",
    )
    parser.add_argument(
        "--read-json",
        metavar="PATH",
        help="Approve one known public read-only JSON path for --probe-panel",
    )
    args = parser.parse_args(argv)
    try:
        configure_logging(stream=sys.stderr)
        options = get_settings().model_dump()
        if args.max_pages is not None:
            options["max_pages"] = args.max_pages
        if args.concurrency is not None:
            options["max_concurrency"] = args.concurrency
        if args.probe_panel:
            options.update(max_pages=1, render_pages=1, check_llms=False)
        config = Settings.model_validate(options)
        result = asyncio.run(_scan(args.url, config, args.probe_panel, args.read_json))
    except (AgentReadyError, httpx.InvalidURL, ValidationError, ValueError) as exc:
        # Avoid printing parser diagnostics that might contain the raw input.
        message = (
            str(exc)
            if isinstance(exc, AgentReadyError)
            else "Invalid URL or scan configuration."
        )
        if args.json:
            print(json.dumps({"error": message}))
        else:
            print(message, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    data = _report(result)
    if args.ai:
        from agentready.api import Report

        report_obj = Report.model_validate(
            {
                key: data[key]
                for key in (
                    "site_score",
                    "pages",
                    "attempted",
                    "failed",
                    "blocked",
                    "duplicates",
                    "discovered",
                    "succeeded",
                    "skipped",
                    "stop_reason",
                    "urls",
                    "warnings",
                    "evaluation",
                    "retries",
                )
                if key in data
            }
            | {"crawl_ms": data.get("elapsed_ms", 0)}
        )
        ai_result = asyncio.run(
            run_agentic_audit(
                report_obj,
                GeminiClient(config),
                target=args.url.partition("?")[0],
                crawl_report=result,
            )
        )
        data["ai_analysis"] = _safe(ai_result.model_dump(mode="json"))
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        # Redirected Windows output may use a legacy encoding.
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(errors="backslashreplace")
        _display(data)
    return 0 if result.succeeded else 1
