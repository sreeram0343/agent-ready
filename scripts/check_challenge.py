"""Exercise the opt-in challenge using only local fixture responses."""

import asyncio
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from agentready.evaluation.navigation import browser_session


async def check(url: str) -> None:
    async with browser_session() as browser:
        context = await browser.new_context()
        page = await context.new_page()
        received = asyncio.Event()

        async def serve(route):
            request = route.request
            if request.url.startswith(url):
                await route.continue_()
            elif request.url == "https://challenges.cloudflare.com/turnstile/v0/api.js":
                await route.fulfill(
                    content_type="application/javascript",
                    body="window.done('test-response')",
                )
            elif request.url.endswith("/v1/analyze"):
                if request.method == "POST" and request.post_data_json == {
                    "url": "https://site.example/",
                    "turnstile_token": "test-response",
                }:
                    received.set()
                await route.fulfill(
                    status=429, headers={"Access-Control-Allow-Origin": "*"}
                )
            else:
                await route.abort()

        await context.route("**/*", serve)
        await page.goto(url)
        await page.get_by_label("Website URL").fill("https://site.example/")
        await page.get_by_role("button", name="Analyze", exact=True).click()
        await asyncio.wait_for(received.wait(), 15)
        await context.close()


if __name__ == "__main__":
    handler = partial(SimpleHTTPRequestHandler, directory="web/dist")
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            asyncio.run(check(f"http://127.0.0.1:{server.server_port}/"))
        finally:
            server.shutdown()
