"""Read optional same-origin sitemap indexes without following XML references."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Iterable
from urllib.parse import urljoin

import httpx
from lxml import etree  # type: ignore[attr-defined]
from pydantic import BaseModel

from agentready.analyzer.fetcher import Fetcher, RequestPolicy
from agentready.analyzer.validator import validate_url
from agentready.core.exceptions import AgentReadyError, WebsiteFetchError

_MAX_MAPS = 16


class SitemapStats(BaseModel):
    """Count documents separately from raw entries and unique crawl URLs."""

    attempted: int = 0
    parsed: int = 0
    missing: int = 0
    entries: int = 0


def locations(body: bytes) -> tuple[bool, list[str]]:
    """Only direct sitemap locations count, never image or video extensions."""
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
    root = etree.fromstring(body, parser)
    kind = etree.QName(root).localname
    if root.getroottree().docinfo.doctype or kind not in {"sitemapindex", "urlset"}:
        raise ValueError("Unsupported sitemap.")
    index = kind == "sitemapindex"
    entry = "sitemap" if index else "url"
    return index, [
        node.text.strip()
        for node in root.iterfind(f"{{*}}{entry}/{{*}}loc")
        if node.text and node.text.strip()
    ]


async def sitemap_pages(
    root: str,
    declared: Iterable[str],
    fetcher: Fetcher,
    allowed: RequestPolicy,
    warnings: list[str],
    stats: SitemapStats,
) -> AsyncIterator[str]:
    """Bound auxiliary work separately from the page budget, including index cycles."""
    pending: deque[str] = deque()
    visited: set[str] = set()
    queued: set[str] = set()

    def enqueue(base: str, raw: str) -> bool:
        """Limit references before expanding a large or circular index."""
        try:
            url = str(httpx.URL(validate_url(urljoin(base, raw))))
        except (AgentReadyError, ValueError, httpx.InvalidURL):
            if "invalid_sitemap" not in warnings:
                warnings.append("invalid_sitemap")
            return True
        if url in queued or url in visited:
            return True
        if len(queued) >= _MAX_MAPS:
            if "sitemap_limit" not in warnings:
                warnings.append("sitemap_limit")
            return False
        queued.add(url)
        pending.append(url)
        return True

    for index, raw in enumerate(declared, 1):
        if index % 128 == 0:
            await asyncio.sleep(0)
        if not enqueue(root, raw):
            break
    if not pending:
        enqueue(root, "/sitemap.xml")

    async def permit(url: str) -> bool:
        if len(visited) >= _MAX_MAPS:
            warnings.append("sitemap_limit")
            return False
        if url in visited or not await allowed(url):
            return False
        visited.add(url)
        return True

    while pending:
        url = pending.popleft()
        try:
            if url in visited:
                continue
            stats.attempted += 1
            doc = await fetcher.fetch(url, sitemap=True, allowed=permit)
            index_map, entries = await asyncio.to_thread(locations, doc.body)
        except WebsiteFetchError as exc:
            if exc.rate_limited or exc.status_code in {401, 403}:
                raise
            if exc.status_code in (404, 410):
                stats.missing += 1
            else:
                warnings.append("sitemap_unavailable")
            continue
        except (AgentReadyError, ValueError, httpx.InvalidURL, etree.XMLSyntaxError):
            warnings.append("invalid_sitemap")
            continue
        stats.parsed += 1
        for index, entry in enumerate(entries, 1):
            # A long list of repeated locations may otherwise monopolize the loop.
            if index % 128 == 0:
                await asyncio.sleep(0)
            if index_map:
                if not enqueue(doc.url, entry):
                    break
            else:
                try:
                    stats.entries += 1
                    yield urljoin(doc.url, entry)
                except ValueError:
                    warnings.append("invalid_location")
