"""Read optional same-origin sitemap indexes without following XML references."""

from collections import deque
from collections.abc import AsyncIterator, Iterable
from urllib.parse import urljoin

import httpx
from lxml import etree

from agentready.analyzer.fetcher import Fetcher, RequestPolicy
from agentready.analyzer.validator import validate_url
from agentready.core.exceptions import AgentReadyError, WebsiteFetchError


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
) -> AsyncIterator[str]:
    """Bound auxiliary work separately from the page budget, including index cycles."""
    pending = deque((root, url) for url in declared)
    if not pending:
        pending.append((root, "/sitemap.xml"))
    visited: set[str] = set()

    async def permit(url: str) -> bool:
        if url in visited or not await allowed(url):
            return False
        visited.add(url)
        return True

    while pending:
        base, raw = pending.popleft()
        try:
            url = str(httpx.URL(validate_url(urljoin(base, raw))))
            if url in visited:
                continue
            if len(visited) >= 16:
                warnings.append("sitemap_limit")
                break
            doc = await fetcher.fetch(url, sitemap=True, allowed=permit)
            index, entries = locations(doc.body)
        except WebsiteFetchError as exc:
            if exc.rate_limited:
                raise
            if exc.status_code not in (404, 410):
                warnings.append("sitemap_unavailable")
            continue
        except (AgentReadyError, ValueError, httpx.InvalidURL, etree.XMLSyntaxError):
            warnings.append("invalid_sitemap")
            continue
        for entry in entries:
            if index:
                pending.append((doc.url, entry))
            else:
                try:
                    yield urljoin(doc.url, entry)
                except ValueError:
                    warnings.append("invalid_location")
