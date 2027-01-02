"""Opt-in cross-domain field checks. Never run live targets in CI."""

import asyncio
import json
from dataclasses import dataclass
from hashlib import sha256

from agentready.analyzer.crawler import CrawlReport, crawl
from agentready.analyzer.fetcher import Fetcher
from agentready.analyzer.parser import Page
from agentready.core.config import Settings
from agentready.core.exceptions import AgentReadyError
from agentready.evaluation.readiness import evaluate
from agentready.evaluation.retrieval import retrieve


@dataclass(frozen=True)
class Case:
    """A preregistered public URL, task and expected answer."""

    url: str
    task: str
    expected: str


CASES = (
    Case("https://scrapeme.live/shop/Bulbasaur/", "product", "Bulbasaur"),
    Case("https://www.demoblaze.com/prod.html?idp_=1", "product", "Samsung galaxy s6"),
    Case(
        "https://flask.palletsprojects.com/en/stable/installation/",
        "install",
        "pip install Flask",
    ),
    Case(
        "https://docs.pytest.org/en/stable/getting-started.html",
        "install",
        "pip install -U pytest",
    ),
    Case(
        "https://requests.readthedocs.io/en/latest/user/install/",
        "install",
        "python -m pip install requests",
    ),
    Case("https://www.gov.uk/register-to-vote", "heading", "Register to vote"),
    Case(
        "https://www.w3.org/WAI/fundamentals/accessibility-intro/",
        "heading",
        "Introduction to Web Accessibility",
    ),
    Case("https://www.iana.org/help/example-domains", "heading", "Example Domains"),
    Case("https://www.open.edu/openlearn/", "heading", "OpenLearn"),
)


def compare(case: Case, page: Page) -> dict[str, str]:
    """Run the planner first. Reference values are used only for grading."""
    report = evaluate(CrawlReport(pages=[page], attempted=1))
    tasks = {trial.task: trial.answer for trial in report.trials}
    direct = retrieve(case.task, [page]).answer
    expected = case.expected.casefold()
    supported = any(expected in text.casefold() for text in page.passages)

    def verdict(answer: str | None) -> str:
        if not supported:
            return "reference_unconfirmed"
        if not answer:
            return "abstained"
        return "match" if answer.casefold() == expected else "mismatch"

    return {
        "adaptive": verdict(tasks[case.task]) if case.task in tasks else "not_planned",
        "direct": verdict(direct),
        "classification": report.classification,
        "passages_sha256": sha256(json.dumps(page.passages).encode()).hexdigest(),
    }


async def run_case(case: Case) -> dict[str, str]:
    """One static page per host, without model calls, rendering or sitemaps."""
    settings = Settings(
        max_pages=1,
        max_concurrency=1,
        render_pages=0,
        check_llms=False,
        gemini_enabled=False,
    )
    try:
        async with Fetcher(settings) as client:
            report = await crawl(case.url, client, timeout=20)
    except AgentReadyError:
        return {
            "stop": "policy_unavailable",
            "direct": "missing",
            "adaptive": "missing",
        }
    if not report.pages:
        status = next((f.status for f in report.failures if f.status), None)
        return {
            "stop": str(status or report.stop_reason),
            "direct": "missing",
            "adaptive": "missing",
        }
    return {"stop": report.stop_reason, **compare(case, report.pages[0])}


async def main() -> None:
    """Emit one row even for failures. Never print third-party text."""
    for case in CASES:
        result = await run_case(case)
        print(json.dumps({"url": case.url, "task": case.task, **result}), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
