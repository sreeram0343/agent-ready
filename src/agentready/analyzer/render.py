"""Optional isolated replay of a fetched document and approved script bytes."""

import asyncio
import re
from collections.abc import Awaitable, Callable

from playwright.async_api import Browser, Error, Route
from playwright.async_api import Page as Tab

from agentready.analyzer.fetcher import Document
from agentready.analyzer.parser import Page, parse_html
from agentready.core.exceptions import AnalysisError

_POLICY = (
    "default-src 'none'; script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; form-action 'none'; frame-src 'none'; "
    "base-uri 'self'; connect-src 'none'; worker-src 'none'"
)


async def probe_panel(tab: Tab, *, wait_ms: int = 900) -> str:
    """Click one non-form disclosure or tab and verify its associated panel."""
    # Prefer content over global navigation and account menus.
    main = tab.locator('main, [role="main"]')
    scope = main.first if await main.count() else tab
    candidates = scope.locator(
        'button[aria-controls][aria-expanded="false"],'
        'button[role="tab"][aria-controls][aria-selected="false"]'
    )
    start = tab.url
    for index in range(min(12, await candidates.count())):
        handle = await candidates.nth(index).element_handle(timeout=200)
        # Pin the element so a rerender cannot retarget a positional locator.
        key = await handle.evaluate("""b => {
            const id = b.getAttribute("aria-controls");
            if (b.form || b.closest("form,a,nav,[role=navigation],[contenteditable]") || b.disabled ||
                b.getAttribute("aria-disabled") === "true" ||
                b.hasAttribute("formaction") || b.hasAttribute("popovertarget") ||
                !/^[a-zA-Z][a-zA-Z0-9_-]{0,99}$/.test(id || "")) return null;
            return id;
        }""")
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,99}", key)
            or not await handle.is_visible()
        ):
            continue
        panel = tab.locator("#" + key)
        if await panel.count() != 1 or await panel.is_visible():
            continue
        is_tab = await handle.get_attribute("role") == "tab"
        if is_tab and await panel.get_attribute("role") != "tabpanel":
            continue
        attr = "aria-selected" if is_tab else "aria-expanded"
        if await handle.get_attribute(attr) != "false":
            continue
        try:
            await handle.click(timeout=800)
            await panel.wait_for(state="visible", timeout=wait_ms)
            if (
                tab.url == start
                and await handle.get_attribute(attr) == "true"
                and await handle.get_attribute("aria-controls") == key
                and (await panel.inner_text(timeout=250)).strip()
            ):
                return "tab_revealed" if is_tab else "disclosure_revealed"
        except Error:
            pass
        return "change_unverified"
    return "no_eligible_control"


async def replay(
    browser: Browser,
    doc: Document,
    assets: dict[str, bytes],
    limit: int,
    *,
    styles: dict[str, bytes] | None = None,
    json_request: tuple[str, Callable[[], Awaitable[bytes | None]]] | None = None,
    capture: Callable[[str], None] | None = None,
    interaction: Callable[[str], None] | None = None,
) -> Page:
    """The browser never fetches a URL. Only the crawler may acquire assets."""
    context = await browser.new_context(
        offline=True,
        service_workers="block",
        accept_downloads=False,
        locale="en-US",
        timezone_id="UTC",
    )
    document_served = False
    locked = False
    pending = asyncio.Event()
    pending.set()
    policy = _POLICY
    if json_request:
        policy = policy.replace("connect-src 'none'", "connect-src 'self'")

    async def serve(route: Route) -> None:
        nonlocal document_served
        request = route.request
        if (
            json_request
            and pending.is_set()
            and document_served
            and request.method == "GET"
            and request.resource_type in {"fetch", "xhr"}
            and request.url == json_request[0]
        ):
            pending.clear()
            try:
                body = await json_request[1]()
                if body is not None:
                    await route.fulfill(
                        body=body,
                        content_type="application/json",
                        headers={"X-Content-Type-Options": "nosniff"},
                    )
                    return
            finally:
                pending.set()
        if not locked and request.method == "GET":
            if (
                request.resource_type == "document"
                and request.url == doc.url
                and not document_served
            ):
                document_served = True
                await route.fulfill(
                    body=doc.body,
                    content_type="text/html; charset=" + (doc.charset or "utf-8"),
                    headers={
                        "Content-Security-Policy": policy
                        + (
                            "; sandbox allow-scripts allow-same-origin"
                            if interaction
                            else ""
                        )
                    },
                )
                return
            if (
                request.resource_type == "stylesheet"
                and styles
                and request.url in styles
            ):
                await route.fulfill(body=styles[request.url], content_type="text/css")
                return
            if request.resource_type == "script" and request.url in assets:
                await route.fulfill(
                    body=assets[request.url], content_type="application/javascript"
                )
                return
        await route.abort()

    try:
        async with asyncio.timeout(13 if json_request else 6):
            await context.route("**/*", serve)
            tab = await context.new_page()
            await tab.goto(doc.url, wait_until="domcontentloaded")
            # An empty shell needs more time than a populated document. Keep a
            # hard stop for perpetual spinners and continuously mutating pages.
            await tab.evaluate("""() => new Promise(resolve => {
                const root = document.documentElement;
                let idle;
                const finish = () => {
                    observer.disconnect();
                    clearTimeout(idle);
                    clearTimeout(deadline);
                    resolve();
                };
                const observe = () => {
                    clearTimeout(idle);
                    const body = document.body;
                    const content = body?.innerText.trim();
                    if (content && !/^loading[.\u2026 ]*$/i.test(content)
                        && !body.querySelector('[aria-busy="true"]')) {
                        idle = setTimeout(finish, 550);
                    }
                };
                const observer = new MutationObserver(observe);
                observer.observe(root, {subtree:true, childList:true, characterData:true,
                    attributes:true, attributeFilter:["aria-busy","hidden"]});
                const deadline = setTimeout(finish, 2500);
                observe();
            })""")
            # A quiet DOM can still have an outstanding hydration request.
            if not pending.is_set():
                await pending.wait()
                await tab.wait_for_timeout(300)
            markup = await tab.evaluate(
                "(limit) => {const html=document.documentElement.outerHTML;return html.length<=limit ? html : null}",
                limit,
            )
            if not markup or len(markup.encode()) > limit:
                raise AnalysisError("Rendered DOM exceeds budget.")
            if capture:
                capture(markup)
            page = await asyncio.to_thread(
                parse_html, markup.encode(), doc.url, "utf-8"
            )
            if interaction:
                from agentready.evaluation.retrieval import restricted

                # Preserve pre-click evidence. After this point even cached
                # scripts and documents cannot be requested again.
                locked = True
                if restricted(page) or tab.url != doc.url:
                    interaction("restricted")
                else:
                    try:
                        async with asyncio.timeout(6 if json_request else 2):
                            interaction(
                                await probe_panel(
                                    tab, wait_ms=4500 if json_request else 900
                                )
                            )
                    except (TimeoutError, Error):
                        interaction("change_unverified")
            return page
    finally:
        await context.close()
