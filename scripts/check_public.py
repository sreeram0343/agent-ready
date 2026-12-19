"""Smoke-test the exact static distribution locally or at its Pages URL."""

import argparse
import asyncio
import json
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from agentready.evaluation.navigation import browser_session

PUBLIC_URL = "https://sreeram0343.github.io/agent-ready/"


async def verify(url: str, revision: str) -> None:
    """Use a synthetic upload and verify that all interaction stays local."""
    report = json.loads(Path("web/app/demo.json").read_text(encoding="utf-8"))[0][
        "report"
    ]
    for item in report["pages"]:
        item["url"] = "https://local.example" + item["path"] + "?key=private-marker"
    async with browser_session() as browser:
        for width in (1280, 375):
            page = await browser.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(15000)
            errors: list[str] = []
            requests: list[str] = []
            page.on("pageerror", lambda exc, log=errors: log.append(type(exc).__name__))
            page.on(
                "request",
                lambda request, log=requests: log.append(request.resource_type),
            )
            response = await page.goto(url + "?release=" + revision)
            assert response and response.status == 200
            assert (
                await page.locator('meta[name="revision"]').get_attribute("content")
                == revision
            )
            await page.get_by_role("heading", name="atlas.example").wait_for()
            assert not await page.locator('input[type="password"]').count()
            assert await page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth"
            )
            assert sorted(requests) == ["document", "script", "stylesheet"]
            requests.clear()
            await page.get_by_label("Scan history").select_option("before")
            await page.get_by_text("No comparison").wait_for()
            await page.get_by_label("Page path").select_option("2")
            picker = page.get_by_label("CLI report")
            await picker.set_input_files(
                {"name": "bad.json", "mimeType": "application/json", "buffer": b"{}"}
            )
            await page.get_by_role("alert").wait_for()
            await picker.set_input_files(
                {
                    "name": "scan.json",
                    "mimeType": "application/json",
                    "buffer": json.dumps(report).encode(),
                }
            )
            await page.get_by_role("heading", name="local.example").wait_for()
            assert "private-marker" not in await page.content()
            await page.get_by_text("Close report").click()
            await page.get_by_role("heading", name="atlas.example").wait_for()
            assert not errors and not requests
            await page.close()
            print(f"Verified {width}px, release {revision}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--revision", default="local")
    args = parser.parse_args()
    if args.live:
        asyncio.run(verify(PUBLIC_URL, args.revision))
        return
    handler = partial(SimpleHTTPRequestHandler, directory="web/dist")
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            asyncio.run(
                verify(f"http://127.0.0.1:{server.server_port}/", args.revision)
            )
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
