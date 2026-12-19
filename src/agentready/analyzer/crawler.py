"""Same-origin, breadth-first website discovery."""

import asyncio
from collections import deque
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx
from playwright.async_api import Error as BrowserError
from protego import Protego
from pydantic import BaseModel, Field, computed_field

from agentready.analyzer.fetcher import USER_AGENT, Document, Fetcher
from agentready.analyzer.parser import Page, parse_html
from agentready.analyzer.render import replay
from agentready.analyzer.sitemap import sitemap_pages
from agentready.analyzer.validator import validate_url
from agentready.core.exceptions import (
    AgentReadyError,
    WebsiteFetchError,
    WebsiteTimeoutError,
)
from agentready.core.logger import get_logger
from agentready.evaluation.navigation import browser_session

logger = get_logger(__name__)


class Failure(BaseModel):
    """Keep diagnostics separate from potentially sensitive exception strings."""

    url: str
    reason: str
    status: int | None = None


class Outcome(BaseModel):
    """A normalized page candidate, with query and fragment removed for storage."""

    path: str
    outcome: str = "skipped"
    reason: str | None = None
    status: int | None = None


class CrawlReport(BaseModel):
    """Budget counts page attempts, including failures, excluding robots.txt."""

    pages: list[Page] = Field(default_factory=list)
    failures: list[Failure] = Field(default_factory=list)
    blocked: int = 0
    duplicates: int = 0
    attempted: int = 0
    urls: list[Outcome] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    stop_reason: str = "frontier_exhausted"
    retries: int = 0
    llms: str = "not_checked"
    browser_outcome: str = "not_checked"
    elapsed_ms: int = 0
    sample_limit: int = Field(default=12, exclude=True)

    @computed_field
    @property
    def discovered(self) -> int:
        return len(self.urls) or self.attempted

    @computed_field
    @property
    def skipped(self) -> int:
        return self.discovered - self.attempted

    @computed_field
    @property
    def succeeded(self) -> int:
        return len(self.pages)

    @computed_field
    @property
    def failed(self) -> int:
        return len(self.failures)


async def crawl(
    start: str,
    fetcher: Fetcher,
    *,
    progress: Callable[[str], None] | None = None,
    timeout: float | None = None,
) -> CrawlReport:
    """Crawl an approved origin using a caller-managed client."""
    seed = str(httpx.URL(validate_url(start)))
    origin = urlsplit(seed)[:2]
    settings = fetcher.settings
    report = CrawlReport(sample_limit=settings.sample_pages)

    async def same_origin(url: str) -> bool:
        return urlsplit(url)[:2] == origin

    root = f"{origin[0]}://{origin[1]}/"
    robots_url = root + "robots.txt"
    clock = asyncio.get_running_loop().time
    started = clock()
    deadline = None if timeout is None else started + timeout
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

    candidates: dict[str, Outcome] = {}
    requested: set[str] = set()
    frontier: deque[str] = deque()
    next_request = clock() + delay
    remaining_bytes = 32 * 1024 * 1024
    remaining_urls = 4 * 1024 * 1024

    def discover(raw: str) -> None:
        """Deduplicate on enqueue, before consuming budget or creating tasks."""
        nonlocal remaining_urls
        if remaining_urls <= 0:
            return
        try:
            url = str(httpx.URL(validate_url(raw)))
        except (AgentReadyError, ValueError, httpx.InvalidURL):
            report.blocked += 1
            return
        if url in candidates:
            report.duplicates += 1
            return
        # Even an unlimited crawl must bound memory on generated URL spaces.
        remaining_urls -= len(url) + 128
        if remaining_urls <= 0:
            report.stop_reason = "discovery_size_limit"
            return
        internal = urlsplit(url)[:2] == origin
        item = Outcome(path=urlsplit(url).path if internal else "(external)")
        candidates[url] = item
        if not internal or not rules.can_fetch(url, USER_AGENT):
            item.reason = "robots_denied" if internal else "external_origin"
            report.blocked += 1
        elif url in requested:
            item.reason = "redirect_alias"
            report.duplicates += 1
        else:
            frontier.append(url)

    async def permitted_path(url: str) -> bool:
        """One clock covers page requests, sitemaps and all redirect hops."""
        nonlocal next_request
        if not await same_origin(url) or not rules.can_fetch(url, USER_AGENT):
            return False
        if delay:
            await asyncio.sleep(max(0, next_request - clock()))
            next_request = clock() + delay
        return True

    async def permit(url: str) -> bool:
        if url in requested:
            report.duplicates += 1
            return False
        if not await permitted_path(url):
            report.blocked += 1
            return False
        requested.add(url)
        return True

    # The cache belongs to this crawl only. Never reuse script bytes across scans.
    assets: dict[str, bytes] = {}
    snapshots: dict[str, str] = {}
    render_budget = settings.render_pages

    async def render(doc: Document, page: Page) -> Page:
        nonlocal render_budget
        if not page.scripted or not render_budget:
            return page
        render_budget -= 1
        try:
            selected = {}
            for script in page.scripts:
                if script not in assets:
                    if len(assets) >= 12:
                        report.warnings.append("script_budget")
                        break
                    try:
                        asset = await fetcher.fetch(
                            script, script=True, allowed=permitted_path
                        )
                        assets[script] = asset.body
                    except WebsiteFetchError as exc:
                        report.warnings.append("script_unavailable")
                        if exc.rate_limited:
                            report.stop_reason = "rate_limited"
                            return page
                        continue
                selected[script] = assets[script]
            async with browser_session(sandbox=True) as browser:
                rendered = await replay(
                    browser, doc, selected, settings.max_response_bytes
                )
            rendered.static_chars = sum(map(len, page.passages))
            rendered.scripted = True
            if not rendered.passages and page.passages:
                report.warnings.append("empty_render")
                return page
            return rendered
        except (BrowserError, AgentReadyError, TimeoutError, ValueError):
            report.warnings.append("render_unavailable")
            return page

    async def visit(url: str) -> Page | Failure:
        nonlocal remaining_bytes
        try:
            try:
                doc = await fetcher.fetch(url, allowed=permit)
            except WebsiteFetchError as exc:
                if exc.rate_limited or not (
                    isinstance(exc, WebsiteTimeoutError)
                    or exc.status_code in {502, 503, 504}
                ):
                    raise
                # One retry inside the original attempt, with fresh DNS and robots checks.
                await asyncio.sleep(0.25)
                if report.stop_reason == "rate_limited":
                    raise
                report.retries += 1
                requested.discard(url)
                doc = await fetcher.fetch(url, allowed=permit)
            remaining_bytes -= len(doc.body)
            if progress:
                progress("downloaded")
            parsed = await asyncio.to_thread(parse_html, doc.body, doc.url, doc.charset)
            if (
                settings.render_pages
                and len(snapshots) < 10
                and not urlsplit(doc.url).query
            ):
                snapshots[urlsplit(doc.url).path] = doc.body.decode("utf8", "replace")
            parsed = await render(doc, parsed)
            if progress:
                progress("parsed")
            return parsed
        except (AgentReadyError, ValueError, httpx.InvalidURL) as exc:
            logger.debug("Page failed (%s)", type(exc).__name__)
            if isinstance(exc, WebsiteFetchError) and exc.rate_limited:
                report.stop_reason = "rate_limited"
            return Failure(
                url=url,
                reason=type(exc).__name__,
                status=getattr(exc, "status_code", None),
            )

    async def batch(urls: list[str]) -> None:
        """Commit in BFS order, retaining finished siblings on deadline cancellation."""
        report.attempted += len(urls)
        tasks = [asyncio.create_task(visit(url)) for url in urls]
        try:
            await asyncio.gather(*tasks)
        finally:
            for url, task in zip(urls, tasks, strict=True):
                item = candidates[url]
                if task.cancelled():
                    result = Failure(url=url, reason="deadline")
                elif task.done():
                    result = task.result()
                else:
                    task.cancel()
                    continue
                if isinstance(result, Failure):
                    item.outcome = "failed"
                    item.reason, item.status = result.reason, result.status
                    report.failures.append(result)
                else:
                    item.outcome = "analyzed"
                    report.pages.append(result)
                    for link in result.links:
                        discover(link.url)

    async def traverse() -> None:
        discover(seed)
        if not frontier:
            report.stop_reason = "robots_denied"
            return
        width = 1 if delay or render_budget else settings.max_concurrency
        while frontier:
            # Only the current depth is eligible, even if a batch has spare capacity.
            level = len(frontier)
            if settings.max_pages and level > settings.max_pages - report.attempted:
                # A finite budget samples one path per section before taking siblings.
                sections: dict[str, deque[str]] = {}
                for link in frontier:
                    section = urlsplit(link).path.split("/")[1]
                    sections.setdefault(section, deque()).append(link)
                frontier.clear()
                active = deque(sections.values())
                while active:
                    group = active.popleft()
                    frontier.append(group.popleft())
                    if group:
                        active.append(group)
            while level:
                urls: list[str] = []
                while level and len(urls) < width:
                    candidate = frontier.popleft()
                    level -= 1
                    if candidate in requested:
                        candidates[candidate].reason = "redirect_alias"
                        report.duplicates += 1
                        continue
                    if (
                        settings.max_pages is not None
                        and report.attempted + len(urls) >= settings.max_pages
                    ):
                        frontier.appendleft(candidate)
                        break
                    urls.append(candidate)
                if not urls:
                    if frontier and report.attempted == settings.max_pages:
                        report.stop_reason = "page_limit"
                        return
                    continue
                await batch(urls)
                if report.stop_reason != "frontier_exhausted":
                    return
                if remaining_bytes <= 0:
                    report.stop_reason = "response_size_limit"
                    return
                # Seed links take priority over sitemap entries at the same depth.
                if urls == [seed] and report.blocked and not report.pages:
                    report.stop_reason = "redirect_blocked"
                    return
                if urls == [seed] and report.attempted != settings.max_pages:
                    try:
                        async for entry in sitemap_pages(
                            root,
                            rules.sitemaps,
                            fetcher,
                            permitted_path,
                            report.warnings,
                        ):
                            discover(entry)
                            if remaining_urls <= 0:
                                return
                    except WebsiteFetchError:
                        report.stop_reason = "rate_limited"
                        return

    try:
        async with asyncio.timeout_at(deadline):
            await traverse()
            if report.pages and report.stop_reason in {
                "frontier_exhausted",
                "page_limit",
            }:
                if settings.check_llms:
                    try:
                        guide = await fetcher.fetch(
                            root + "llms.txt", robots=True, allowed=permitted_path
                        )
                        report.llms = (
                            "markdown_heading"
                            if guide.body.lstrip().startswith(b"# ")
                            else "unrecognized"
                        )
                    except WebsiteFetchError as exc:
                        report.llms = (
                            "absent" if exc.status_code in {404, 410} else "unavailable"
                        )
                        if exc.rate_limited:
                            report.stop_reason = "rate_limited"
                if snapshots:
                    from agentready.evaluation.navigation import check_snapshot_link

                    report.browser_outcome = await check_snapshot_link(
                        report.pages, snapshots
                    )
    except TimeoutError:
        report.stop_reason = "deadline"
    report.urls = list(candidates.values())
    report.elapsed_ms = round((clock() - started) * 1000)
    for item in report.urls:
        if item.outcome == "skipped" and item.reason is None:
            item.reason = report.stop_reason
    report.warnings = list(dict.fromkeys(report.warnings))
    logger.info(
        "crawl_complete discovered=%d attempted=%d succeeded=%d skipped=%d failed=%d reason=%s",
        report.discovered,
        report.attempted,
        report.succeeded,
        report.skipped,
        report.failed,
        report.stop_reason,
    )
    return report
