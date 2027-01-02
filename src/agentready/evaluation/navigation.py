"""Run link-following tasks on in-memory HTML with no live website access."""

import asyncio
import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from enum import StrEnum
from pathlib import Path
from urllib.parse import urldefrag, urlsplit

from playwright.async_api import Browser, Error, Route, async_playwright
from playwright.async_api import TimeoutError as BrowserTimeout
from pydantic import BaseModel, ConfigDict, Field

from agentready.analyzer.parser import Page
from agentready.core.exceptions import AnalysisError
from agentready.evaluation import ORIGIN


class Task(BaseModel):
    """Click exact accessible names and verify both location and visible heading."""

    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, str_min_length=1
    )
    start: str = Field(default="/", pattern=r"^/[^?#\s]*$")
    links: list[str] = Field(min_length=1, max_length=10)
    destination: str = Field(pattern=r"^/[^?#\s]*$")
    heading: str


class Outcome(StrEnum):
    SUCCESS = "success"
    MISSING = "missing_link"
    AMBIGUOUS = "ambiguous_link"
    BLOCKED = "blocked_target"
    WRONG_PAGE = "wrong_destination"
    WRONG_HEADING = "missing_heading"
    TIMEOUT = "timeout"
    ERROR = "browser_error"


class Run(BaseModel):
    """Keep only progress and outcome, without browser logs or page data."""

    outcome: Outcome
    clicks: int = 0


async def check_snapshot_link(
    pages: list[Page], snapshots: dict[str, str], *, browser: Browser | None = None
) -> str:
    """Replay one observed internal link without visiting the live destination."""
    destinations = {page.url: page for page in pages}
    for page in pages:
        start = urlsplit(page.url).path
        if (
            start not in snapshots
            or urlsplit(page.url).query
            or (page.scripted and page.static_chars is None)
        ):
            continue
        for link in page.links:
            target = destinations.get(link.url)
            path = urlsplit(link.url).path
            if (
                not target
                or (target.scripted and target.static_chars is None)
                or not link.text
                or path == start
                or path not in snapshots
                or urlsplit(link.url).query
            ):
                continue
            heading = next(
                (h.text for h in target.headings if h.level == 1 and h.text), None
            )
            if not heading:
                continue
            try:
                task = Task(
                    start=start, links=[link.text], destination=path, heading=heading
                )
                origin = (
                    urlsplit(page.url)._replace(path="", query="", fragment="").geturl()
                )
                # Reuse the process, but isolate each click test in a fresh context.
                if browser is not None:
                    return (
                        await navigate(
                            browser, task, snapshots, timeout=4, origin=origin
                        )
                    ).outcome.value
                async with browser_session(sandbox=True) as isolated:
                    return (
                        await navigate(
                            isolated, task, snapshots, timeout=4, origin=origin
                        )
                    ).outcome.value
            except (ValueError, AnalysisError):
                return "browser_unavailable"
    return "no_replayable_link"


@asynccontextmanager
async def browser_session(*, sandbox: bool = False) -> AsyncIterator[Browser]:
    """Reuse the browser process, never a task's cookies or storage."""
    try:
        async with async_playwright() as engine:
            # Use an installed Windows browser when bundled Chromium is absent.
            channel = None
            if os.name == "nt" and not Path(engine.chromium.executable_path).exists():
                channel = "msedge"
            browser = await engine.chromium.launch(
                channel=channel, headless=True, chromium_sandbox=sandbox
            )
            try:
                yield browser
            finally:
                await browser.close()
    except (Error, OSError):
        raise AnalysisError(
            "Browser unavailable. Run python -m playwright install chromium."
        ) from None


async def navigate(
    browser: Browser,
    task: Task,
    pages: Mapping[str, str],
    *,
    timeout: float = 10,
    origin: str = ORIGIN,
) -> Run:
    """Replay only supplied snapshots. No action can submit forms or fetch live HTML."""
    snapshots = {
        origin + path: body for path, body in pages.items() if path.startswith("/")
    }
    clicks = 0

    async def serve(route: Route) -> None:
        request = route.request
        if (
            request.method != "GET"
            or request.resource_type != "document"
            or request.url not in snapshots
        ):
            await route.abort()
            return
        await route.fulfill(
            content_type="text/html; charset=utf-8",
            body=snapshots[request.url],
            headers={
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'self'"
            },
        )

    if origin + task.start not in snapshots:
        return Run(outcome=Outcome.BLOCKED)
    context = await browser.new_context(
        offline=True,
        java_script_enabled=False,
        service_workers="block",
        accept_downloads=False,
        locale="en-US",
        timezone_id="UTC",
    )
    try:
        async with asyncio.timeout(timeout):
            await context.route("**/*", serve)
            page = await context.new_page()
            await page.goto(origin + task.start)
            for name in task.links:
                # Role locators follow the accessibility tree, including aria-label.
                link = page.get_by_role("link", name=name, exact=True)
                count = await link.count()
                if count != 1:
                    return Run(
                        outcome=Outcome.MISSING if not count else Outcome.AMBIGUOUS,
                        clicks=clicks,
                    )
                target = await link.evaluate("""a => a instanceof HTMLAnchorElement &&
                    a.hasAttribute('href') && !a.hasAttribute('download') &&
                    (!a.target || a.target === '_self') ? a.href : ''""")
                if urldefrag(target).url not in snapshots:
                    return Run(outcome=Outcome.BLOCKED, clicks=clicks)
                await link.click()
                clicks += 1
                await page.wait_for_load_state("domcontentloaded")

            if urldefrag(page.url).url != origin + task.destination:
                return Run(outcome=Outcome.WRONG_PAGE, clicks=clicks)
            headings = page.get_by_role("heading", name=task.heading, exact=True)
            for heading in await headings.all():
                if await heading.is_visible():
                    return Run(outcome=Outcome.SUCCESS, clicks=clicks)
            return Run(outcome=Outcome.WRONG_HEADING, clicks=clicks)
    except (TimeoutError, BrowserTimeout):
        return Run(outcome=Outcome.TIMEOUT, clicks=clicks)
    except Error:
        return Run(outcome=Outcome.ERROR, clicks=clicks)
    finally:
        await context.close()
