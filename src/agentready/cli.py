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


async def _scan(url: str, settings: Settings) -> CrawlReport:
    """Keep socket cleanup inside the event loop, including on cancellation."""
    async with Fetcher(settings) as client:
        return await crawl(url, client)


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
    args = parser.parse_args(argv)
    try:
        configure_logging(stream=sys.stderr)
        options = get_settings().model_dump()
        if args.max_pages is not None:
            options["max_pages"] = args.max_pages
        if args.concurrency is not None:
            options["max_concurrency"] = args.concurrency
        result = asyncio.run(_scan(args.url, Settings.model_validate(options)))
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
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        # Redirected Windows output may use a legacy encoding.
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(errors="backslashreplace")
        _display(data)
    return 0 if result.succeeded else 1
