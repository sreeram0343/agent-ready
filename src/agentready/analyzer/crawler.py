"""Same-origin, breadth-first website discovery."""

import asyncio
import json
import re
from collections import deque
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx
from protego import Protego
from pydantic import BaseModel, Field, computed_field

from agentready.analyzer.fetcher import USER_AGENT, Document, Fetcher
from agentready.analyzer.parser import Page, parse_html
from agentready.analyzer.sitemap import SitemapStats, sitemap_pages
from agentready.analyzer.validator import validate_url
from agentready.core.exceptions import (
    AgentReadyError,
    WebsiteFetchError,
    WebsiteTimeoutError,
)
from agentready.core.logger import get_logger
from agentready.evaluation.retrieval import restricted, task_terms, tokens

logger = get_logger(__name__)
MAX_PAGE_BYTES_TOTAL = 32 * 1024 * 1024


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
    sitemap: SitemapStats | None = None
    warnings: list[str] = Field(default_factory=list)
    stop_reason: str = "frontier_exhausted"
    retries: int = 0
    llms: str = "not_checked"
    browser_outcome: str = "not_checked"
    json_read: str = "disabled"
    interactive_outcome: str = "not_requested"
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
    probe: bool = False,
    data_path: str | None = None,
) -> CrawlReport:
    """Crawl an approved origin using a caller-managed client."""
    seed = str(httpx.URL(validate_url(start)))
    origin = urlsplit(seed)[:2]
    settings = fetcher.settings
    report = CrawlReport(sample_limit=settings.sample_pages)
    if probe:
        report.interactive_outcome = "not_rendered"

    async def same_origin(url: str) -> bool:
        return urlsplit(url)[:2] == origin

    root = f"{origin[0]}://{origin[1]}/"
    data_url = None
    if data_path is not None:
        # No arbitrary URL, credential, action parameter or browser-chosen path.
        if (
            not probe
            or origin[0] != "https"
            or len(data_path) > 256
            or not re.fullmatch(
                r"/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+(?:\.json)?/?(?:\?page=[1-9][0-9]{0,2})?",
                data_path,
            )
        ):
            raise ValueError("Expected one public HTTPS JSON path.")
        data_url = root.rstrip("/") + data_path
        report.json_read = "not_requested"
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
    # Preserve ownership across retries, including every hop in a redirect chain.
    requested: dict[str, str] = {}
    frontier: deque[str] = deque()
    next_request = clock() + delay
    remaining_bytes = MAX_PAGE_BYTES_TOTAL
    remaining_urls = 4 * 1024 * 1024

    queries: dict[str, set[str]] = {}
    priorities: dict[str, str] = {}
    products: set[str] = set()

    def discover(raw: str, label: str = "") -> None:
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
            if report.stop_reason == "frontier_exhausted":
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
            if queries:
                terms = tokens(urlsplit(url).path + " " + label[:200])
                for task, query in queries.items():
                    if terms & query:
                        priorities[url] = task
                        break

    async def permitted_path(url: str) -> bool:
        """One clock covers page requests, sitemaps and all redirect hops."""
        nonlocal next_request
        if report.stop_reason not in {"frontier_exhausted", "page_limit"}:
            return False
        if not await same_origin(url) or not rules.can_fetch(url, USER_AGENT):
            return False
        if delay:
            await asyncio.sleep(max(0, next_request - clock()))
            next_request = clock() + delay
        return True

    def back_off(exc: WebsiteFetchError) -> bool:
        """Stop scheduling work on an explicit denial or a request to slow down."""
        if exc.status_code in {401, 403}:
            report.stop_reason = "access_restricted"
        elif exc.rate_limited:
            report.stop_reason = "rate_limited"
        return report.stop_reason in {"access_restricted", "rate_limited"}

    # The cache belongs to this crawl only. Never reuse script bytes across scans.
    assets: dict[str, bytes] = {}
    snapshots: dict[str, str] = {}
    render_budget = settings.render_pages
    # P3-2: lazily launch at most one sandboxed browser instance per crawl.
    browser_cm: Any = None
    shared_browser: Any = None
    # P3-10: bound concurrent in-flight response memory upfront based on max_response_bytes.
    mem_slots = max(
        1,
        min(
            settings.max_concurrency, 16_000_000 // max(1, settings.max_response_bytes)
        ),
    )
    fetch_sem = asyncio.Semaphore(mem_slots)

    async def render(doc: Document, page: Page) -> Page:
        nonlocal render_budget, browser_cm, shared_browser
        if not page.scripted or not render_budget:
            return page
        render_budget -= 1
        try:
            # P3-1: import Playwright helpers lazily only when rendering is enabled.
            from agentready.analyzer.render import replay
            from agentready.evaluation.navigation import browser_session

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
                        if back_off(exc):
                            return page
                        continue
                selected[script] = assets[script]
            styles: dict[str, bytes] = {}
            if probe and doc.url == seed:
                # CSS determines whether a panel is hidden. Never follow imports
                # or let the browser download an arbitrary subresource.
                budget = 2_000_000
                local = [url for url in page.stylesheets if urlsplit(url)[:2] == origin]
                for url in local[:6]:
                    try:
                        sheet = await fetcher.fetch(
                            url, stylesheet=True, allowed=permitted_path
                        )
                    except WebsiteFetchError as exc:
                        report.warnings.append("stylesheet_unavailable")
                        if back_off(exc):
                            return page
                        continue
                    budget -= len(sheet.body)
                    if budget < 0:
                        report.warnings.append("stylesheet_budget")
                        break
                    styles[url] = sheet.body
            if shared_browser is None:
                browser_cm = browser_session(sandbox=True)
                shared_browser = await browser_cm.__aenter__()
            # Preserve the hydrated DOM only in the crawl-local snapshot store.
            path = urlsplit(doc.url).path

            def capture(markup: str) -> None:
                if path in snapshots and not urlsplit(doc.url).query:
                    snapshots[path] = markup

            def record(outcome: str) -> None:
                report.interactive_outcome = outcome

            async def read_once() -> bytes | None:
                if data_url is None or report.json_read != "not_requested":
                    return None
                report.json_read = "unavailable"
                # A separate client carries no page cookies or browser headers.
                small = settings.model_copy(
                    update={
                        "max_redirects": 0,
                        "max_response_bytes": min(262144, settings.max_response_bytes),
                        "request_timeout": min(settings.request_timeout, 4),
                    }
                )
                try:
                    async with Fetcher(small) as reader:
                        response = await reader.fetch(
                            data_url, json_doc=True, allowed=permitted_path
                        )
                    if not isinstance(json.loads(response.body), (list, dict)):
                        return None
                except WebsiteFetchError as exc:
                    back_off(exc)
                    return None
                except (ValueError, RecursionError):
                    return None
                report.json_read = "fetched"
                return response.body

            rendered = await replay(
                shared_browser,
                doc,
                selected,
                settings.max_response_bytes,
                capture=capture,
                styles=styles,
                json_request=(data_url, read_once)
                if data_url and doc.url == seed
                else None,
                interaction=record if probe and doc.url == seed else None,
            )
            rendered.static_chars = sum(map(len, page.passages))
            rendered.scripted = True
            if not rendered.passages and page.passages:
                report.warnings.append("empty_render")
                return page
            return rendered
        except Exception as exc:
            if type(exc).__name__ == "Error" or isinstance(
                exc, (AgentReadyError, TimeoutError, ValueError)
            ):
                report.warnings.append("render_unavailable")
                return page
            raise

    async def visit(url: str) -> Page | Failure | None:
        nonlocal remaining_bytes
        alias = False

        async def permit(hop: str) -> bool:
            nonlocal alias
            if hop in requested and requested[hop] != url:
                report.duplicates += 1
                alias = True
                return False
            if not await permitted_path(hop):
                report.blocked += 1
                return False
            requested[hop] = url
            return True

        try:
            async with fetch_sem:
                try:
                    doc = await fetcher.fetch(url, allowed=permit)
                except WebsiteFetchError as exc:
                    if back_off(exc) or not (
                        isinstance(exc, WebsiteTimeoutError)
                        or exc.status_code in {502, 503, 504}
                    ):
                        raise
                    # One retry inside the original attempt, with fresh DNS and robots checks.
                    await asyncio.sleep(0.25)
                    if report.stop_reason != "frontier_exhausted":
                        raise
                    report.retries += 1
                    doc = await fetcher.fetch(url, allowed=permit)
            remaining_bytes -= len(doc.body)
            if progress:
                progress("downloaded")
            parsed = await asyncio.to_thread(parse_html, doc.body, doc.url, doc.charset)
            # Do not treat an access challenge as content or run its scripts.
            if restricted(parsed):
                report.stop_reason = "access_restricted"
                return Failure(url=url, reason="access_restricted")
            if (
                settings.render_pages
                and len(snapshots) < 10
                and not urlsplit(doc.url).query
            ):
                snapshots[urlsplit(doc.url).path] = doc.body.decode("utf8", "replace")
            parsed = await render(doc, parsed)
            if parsed.static_chars is not None and restricted(parsed):
                report.stop_reason = "access_restricted"
                return Failure(url=url, reason="access_restricted")
            if progress:
                progress("parsed")
            return parsed
        except (AgentReadyError, ValueError, httpx.InvalidURL) as exc:
            if alias:
                return None
            logger.debug("Page failed (%s)", type(exc).__name__)
            if isinstance(exc, WebsiteFetchError):
                back_off(exc)
            return Failure(
                url=url,
                reason=type(exc).__name__,
                status=getattr(exc, "status_code", None),
            )

    async def batch(urls: list[str]) -> None:
        """Commit in BFS order, retaining finished siblings on deadline cancellation."""
        report.attempted += len(urls)
        # Reserve siblings before launching so redirect timing cannot steal a slot.
        requested.update((url, url) for url in urls)
        tasks = [asyncio.create_task(visit(url)) for url in urls]
        try:
            await asyncio.gather(*tasks)
        finally:
            completed: list[Page] = []
            for url, task in zip(urls, tasks, strict=True):
                item = candidates[url]
                if task.cancelled():
                    result = Failure(url=url, reason="deadline")
                elif task.done():
                    result = task.result()
                else:
                    task.cancel()
                    continue
                if result is None:
                    item.outcome = "redirected"
                    item.reason = "redirect_alias"
                elif isinstance(result, Failure):
                    item.outcome = "failed"
                    item.reason, item.status = result.reason, result.status
                    report.failures.append(result)
                else:
                    item.outcome = "analyzed"
                    report.pages.append(result)
                    completed.append(result)
            # Commit every completed sibling before a large link list can time out.
            if urls == [seed] and completed:
                queries.update(task_terms(completed[0]))
            for page in completed:
                products.update(page.product_links)
                for index, link in enumerate(page.links, 1):
                    if index % 128 == 0:
                        await asyncio.sleep(0)
                    discover(link.url, link.text)
                    if remaining_urls <= 0:
                        break

    async def traverse() -> None:
        discover(seed)
        if not frontier:
            report.stop_reason = "robots_denied"
            return
        width = 1 if delay or render_budget else mem_slots
        while frontier:
            # Only the current depth is eligible, even if a batch has spare capacity.
            level = len(frontier)
            if deadline is not None or (
                settings.max_pages and level > settings.max_pages - report.attempted
            ):
                # Give each task one early opportunity without starving other sections.
                first: dict[str, str] = {}
                sections: dict[str, deque[str]] = {}
                # Cap the product prefix at the evaluation sample budget.
                # Deduplicated image links inherit the heading's card evidence.
                details = []
                for link in frontier:
                    if link in products and len(details) < report.sample_limit:
                        details.append(link)
                        continue
                    task = priorities.get(link)
                    if task and task not in first:
                        first[task] = link
                        continue
                    section = urlsplit(link).path.split("/")[1]
                    sections.setdefault(section, deque()).append(link)
                frontier.clear()
                frontier.extend(details)
                frontier.extend(first.values())
                active = deque(sections.values())
                while active:
                    group = active.popleft()
                    frontier.append(group.popleft())
                    if group:
                        active.append(group)
            while level:
                urls: list[str] = []
                # Reserve a full response for every sibling before scheduling.
                # Completed batches return unused capacity through actual byte counts.
                capacity = min(width, remaining_bytes // settings.max_response_bytes)
                if not capacity:
                    report.stop_reason = "response_size_limit"
                    return
                while level and len(urls) < capacity:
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
                        report.sitemap = SitemapStats()
                        async for entry in sitemap_pages(
                            root,
                            rules.sitemaps,
                            fetcher,
                            permitted_path,
                            report.warnings,
                            report.sitemap,
                        ):
                            discover(entry)
                            if remaining_urls <= 0:
                                return
                    except WebsiteFetchError as exc:
                        back_off(exc)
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
                            root + "llms.txt", markdown=True, allowed=permitted_path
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
                        back_off(exc)
                if snapshots:
                    from agentready.evaluation.navigation import check_snapshot_link

                    report.browser_outcome = await check_snapshot_link(
                        report.pages, snapshots, browser=shared_browser
                    )
    except TimeoutError:
        report.stop_reason = "deadline"
    finally:
        if browser_cm is not None:
            await browser_cm.__aexit__(None, None, None)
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
