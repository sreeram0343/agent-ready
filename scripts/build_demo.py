"""Regenerate the dashboard example from synthetic pages with the real rubric."""

import json
from pathlib import Path

from agentready.analyzer.crawler import CrawlReport
from agentready.analyzer.parser import parse_html
from agentready.api import summarize

TARGET = "https://atlas.example/"


def example(revised: bool) -> dict:
    """Replay two stages of a fictional documentation site."""
    pages = []
    for index, slug in enumerate(("", "guides", "reference", "pricing", "support")):
        title = slug.title() or "Atlas"
        head = f'<title>{title}</title><link rel="canonical" href="/{slug}">'
        if index < (3 if revised else 1):
            head += f'<meta name="description" content="{title} documentation">'
        body = f'<h1>{title}</h1><a href="/guides">Guides</a>'
        body += (
            "<p>Atlas documentation for developers working with the command line.</p>"
        )
        if slug == "guides":
            body += "<p>Installation</p><code>pip install atlas-example</code>"
        if not revised or index == 4:
            body += "<img src='/hero.png'>"
        if index < (4 if revised else 2):
            body = f"<main>{body}</main>"
        else:
            body += "<h3>Details</h3>"
        lang = 'lang="en"' if revised and index in (0, 1) else ""
        html = f"<html {lang}><head>{head}</head><body>{body}</body></html>"
        pages.append(parse_html(html.encode(), TARGET + slug))
    report = summarize(CrawlReport(pages=pages, attempted=len(pages)))
    # Keep demo data reproducible. No wall-clock measurement is shown for fixtures.
    snapshot = report.model_dump(mode="json")
    snapshot["evaluation"].pop("latency_ms")
    for trial in snapshot["evaluation"]["trials"]:
        trial.pop("elapsed_ms")
    return {
        "id": "after" if revised else "before",
        "target": TARGET,
        "created_at": f"2026-12-{18 if revised else 11}T10:00:00Z",
        "score": report.site_score,
        "report": snapshot,
    }


if __name__ == "__main__":
    output = Path(__file__).resolve().parents[1] / "web/app/demo.json"
    output.write_text(
        json.dumps([example(True), example(False)], indent=2) + "\n", encoding="utf-8"
    )
