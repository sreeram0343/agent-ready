"""Same-origin, breadth-first website discovery."""

import asyncio
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

import httpx
from protego import Protego
from pydantic import BaseModel, Field, computed_field

from agentready.analyzer.fetcher import USER_AGENT, Fetcher
from agentready.analyzer.parser import Page, parse_html
from agentready.analyzer.validator import validate_url
from agentready.core.exceptions import AgentReadyError, WebsiteFetchError
from agentready.core.logger import get_logger

logger = get_logger(__name__)


class Failure(BaseModel):
    """Keep diagnostics separate from potentially sensitive exception strings."""

    url: str
    reason: str
    status: int | None = None


class CrawlReport(BaseModel):
    """Budget counts page attempts, including failures, excluding robots.txt."""

    pages: list[Page] = Field(default_factory=list)
    failures: list[Failure] = Field(default_factory=list)
    blocked: int = 0
    duplicates: int = 0
    attempted: int = 0

    @computed_field
    @property
    def succeeded(self) -> int:
        return len(self.pages)

    @computed_field
    @property
    def failed(self) -> int:
        return len(self.failures)


async def crawl(
    start: str, fetcher: Fetcher, *, progress: Callable[[str], None] | None = None
) -> CrawlReport:
    """Crawl an approved origin using a caller-managed client."""
    seed = str(httpx.URL(validate_url(start)))
    origin = urlsplit(seed)[:2]
    settings = fetcher.settings
    report = CrawlReport()

    async def same_origin(url: str) -> bool:
        return urlsplit(url)[:2] == origin

    robots_url = f"{origin[0]}://{origin[1]}/robots.txt"
    try:
        robots = await fetcher.fetch(robots_url, robots=True, allowed=same_origin)
        text = robots.body.decode("utf-8-sig", errors="replace")
    except WebsiteFetchError as exc:
        # Only an explicitly missing policy permits unrestricted discovery.
        if exc.status_code not in (404, 410):
            raise WebsiteFetchError(
                "Unable to verify robots policy.", exc.status_code
            ) from None
        text = ""

    rules = Protego.parse(text)
    if progress:
        progress("policy_checked")
    delay = rules.crawl_delay(USER_AGENT) or 0
    rate = rules.request_rate(USER_AGENT)
    if rate:
        if not rate.requests:
            raise WebsiteFetchError("Invalid robots request rate.")
        delay = max(delay, rate.seconds / rate.requests)
    if delay >= settings.request_timeout:
        raise WebsiteFetchError("Robots delay exceeds request deadline.")

    seen: set[str] = set()
    requested: set[str] = set()
    clock = asyncio.get_running_loop().time
    next_request = clock() + delay

    async def permitted_path(url: str) -> bool:
        return await same_origin(url) and rules.can_fetch(url, USER_AGENT)

    async def permit(url: str) -> bool:
        """Recheck policy on each hop, including redirects to other paths."""
        nonlocal next_request
        if not await permitted_path(url):
            report.blocked += 1
            return False
        if url in requested:
            report.duplicates += 1
            return False
        requested.add(url)
        if delay:
            # Delayed crawls use one worker, so redirects share this clock too.
            await asyncio.sleep(max(0, next_request - clock()))
            next_request = clock() + delay
        return True

    async def visit(url: str) -> Page | Failure:
        try:
            doc = await fetcher.fetch(url, allowed=permit)
            if progress:
                progress("downloaded")
            # Parsing is synchronous. Keep it off the event loop during other reads.
            parsed = await asyncio.to_thread(parse_html, doc.body, doc.url, doc.charset)
            if progress:
                progress("parsed")
            return parsed
        except (AgentReadyError, ValueError, httpx.InvalidURL) as exc:
            logger.debug("Page failed (%s)", type(exc).__name__)
            return Failure(
                url=url,
                reason=type(exc).__name__,
                status=getattr(exc, "status_code", None),
            )

    frontier = [seed]
    width = 1 if delay else settings.max_concurrency
    while frontier and report.attempted < settings.max_pages:
        # BFS finishes this entire depth before scheduling children. Gather
        # preserves input order even when sibling responses finish out of order.
        children: list[str] = []
        batch: list[str] = []
        for candidate in frontier:
            if report.attempted >= settings.max_pages:
                break
            try:
                url = str(httpx.URL(candidate))
            except httpx.InvalidURL:
                report.blocked += 1
                continue
            if url in seen or url in requested:
                report.duplicates += 1
                continue
            seen.add(url)
            if not await permitted_path(url):
                report.blocked += 1
                continue
            batch.append(url)
            report.attempted += 1
            if len(batch) == width or report.attempted == settings.max_pages:
                children.extend(await _batch(batch, visit, report))
                batch.clear()
        if batch:
            children.extend(await _batch(batch, visit, report))
        frontier = children
    return report


async def _batch(
    urls: list[str],
    visit: Callable[[str], Awaitable[Page | Failure]],
    report: CrawlReport,
) -> list[str]:
    """Limit live tasks to one batch and retain successes alongside failures."""
    children: list[str] = []
    for result in await asyncio.gather(*(visit(url) for url in urls)):
        if isinstance(result, Failure):
            report.failures.append(result)
        else:
            report.pages.append(result)
            children.extend(link.url for link in result.links)
    return children
