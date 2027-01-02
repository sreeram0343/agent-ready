"""Optional isolated replay of a fetched document and approved script bytes."""

import asyncio
from collections.abc import Callable

from playwright.async_api import Browser, Route

from agentready.analyzer.fetcher import Document
from agentready.analyzer.parser import Page, parse_html
from agentready.core.exceptions import AnalysisError

_POLICY = (
    "default-src 'none'; script-src 'self' 'unsafe-inline'; "
    "style-src 'unsafe-inline'; form-action 'none'; frame-src 'none'; "
    "base-uri 'self'; connect-src 'none'; worker-src 'none'"
)


async def replay(
    browser: Browser,
    doc: Document,
    assets: dict[str, bytes],
    limit: int,
    *,
    capture: Callable[[str], None] | None = None,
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

    async def serve(route: Route) -> None:
        nonlocal document_served
        request = route.request
        if request.method == "GET":
            if (
                request.resource_type == "document"
                and request.url == doc.url
                and not document_served
            ):
                document_served = True
                await route.fulfill(
                    body=doc.body,
                    content_type="text/html; charset=" + (doc.charset or "utf-8"),
                    headers={"Content-Security-Policy": _POLICY},
                )
                return
            if request.resource_type == "script" and request.url in assets:
                await route.fulfill(
                    body=assets[request.url], content_type="application/javascript"
                )
                return
        await route.abort()

    try:
        async with asyncio.timeout(6):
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
            markup = await tab.evaluate(
                "(limit) => {const html=document.documentElement.outerHTML;return html.length<=limit ? html : null}",
                limit,
            )
            if not markup or len(markup.encode()) > limit:
                raise AnalysisError("Rendered DOM exceeds budget.")
            if capture:
                capture(markup)
            return await asyncio.to_thread(
                parse_html, markup.encode(), doc.url, "utf-8"
            )
    finally:
        await context.close()
