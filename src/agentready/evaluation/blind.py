"""External catalog benchmark. Never pass catalog labels to the evaluator."""

import asyncio
import json
import re
from hashlib import sha256
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from agentready.analyzer.crawler import CrawlReport, crawl
from agentready.analyzer.fetcher import Document, Fetcher
from agentready.analyzer.parser import Page
from agentready.core.config import Settings
from agentready.evaluation.readiness import evaluate

ROOT = "https://books.toscrape.com/"
COUNT = 5


class CatalogFetcher(Fetcher):
    """Record the listing through the same robots and transport policy as a scan."""

    listing = ""

    async def fetch(self, url: str, **kwargs: Any) -> Document:
        doc = await super().fetch(url, **kwargs)
        if doc.url == ROOT:
            self.listing = doc.body.decode("utf-8")
        return doc


def references(html: str) -> dict[str, dict[str, str]]:
    """Read independent catalog metadata, without using AgentReady extraction."""
    labels = {}
    for card in BeautifulSoup(html, "lxml").select("article.product_pod")[:COUNT]:
        link = card.select_one("h3 a[title][href]")
        price = card.select_one(".price_color")
        if link and price:
            url = urljoin(ROOT, str(link["href"]))
            amount = price.get_text(strip=True)
            name = str(link["title"]).strip()
            if (
                name
                and url.startswith(ROOT + "catalogue/")
                and re.fullmatch(r"\u00a3[0-9]+\.[0-9]{2}", amount)
            ):
                labels[url] = {"product": name, "price": amount}
    if len(labels) != COUNT:
        raise ValueError("Incomplete reference catalog")
    return labels


def predict(pages: list[Page]) -> dict[str, dict[str, str]]:
    """Plan tasks independently on each detail document before reading labels."""
    predictions = {}
    for page in pages:
        if page.url == ROOT:
            continue
        result = evaluate(CrawlReport(pages=[page], attempted=1))
        predictions[page.url] = {
            trial.task: trial.answer
            for trial in result.trials
            if trial.status == "verified" and trial.answer
        }
    return predictions


def grade(
    labels: dict[str, dict[str, str]], predictions: dict[str, dict[str, str]]
) -> dict:
    """Keep unavailable pages in the denominator and distinguish abstentions."""
    scores = {}
    for task in ("product", "price"):
        correct = wrong = abstained = missing = 0
        for url, reference in labels.items():
            if url not in predictions:
                missing += 1
            elif task not in predictions[url]:
                abstained += 1
            elif predictions[url][task] == reference[task]:
                correct += 1
            else:
                wrong += 1
        scores[task] = dict(
            correct=correct,
            wrong=wrong,
            abstained=abstained,
            missing=missing,
            total=len(labels),
        )
    return scores


async def benchmark() -> dict:
    """One sequential public crawl. Restrict each request to the existing policies."""
    settings = Settings(
        gemini_enabled=False,
        max_pages=COUNT + 1,
        max_concurrency=1,
        render_pages=0,
        check_llms=False,
    )
    client = CatalogFetcher(settings)
    direct = {}
    async with client:
        report = await crawl(ROOT, client, timeout=60)
        predictions = predict(report.pages)
        labels = references(client.listing)
        # Separate discovery failures from extraction. Only URLs cross this
        # boundary. Every fresh seed still goes through crawl's robots checks.
        if report.stop_reason in {"page_limit", "frontier_exhausted"}:
            single = settings.model_copy(update={"max_pages": 1})
            async with Fetcher(single) as reader:
                for url in labels:
                    await asyncio.sleep(1)
                    detail = await crawl(url, reader, timeout=15)
                    direct.update(predict(detail.pages))
                    if detail.stop_reason not in {"page_limit", "frontier_exhausted"}:
                        break
    return {
        "stop": report.stop_reason,
        "catalog_sha256": sha256(
            json.dumps(labels, sort_keys=True).encode()
        ).hexdigest(),
        "discovery": grade(labels, predictions),
        "direct": grade(labels, direct),
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(benchmark()), indent=2))
