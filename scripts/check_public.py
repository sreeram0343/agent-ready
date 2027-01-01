"""Smoke-test the exact static distribution locally or at its Pages URL."""

import argparse
import asyncio
import json
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from agentready.evaluation.navigation import browser_session

PUBLIC_URL = "https://agentready-sreeram.vercel.app/"
TARGET = "https://sreeram0343.github.io/agent-ready/"


async def verify(url: str, revision: str) -> None:
    """Verify offline privacy before exercising the scanner separately."""
    report = json.loads(Path("web/app/demo.json").read_text(encoding="utf-8"))[0][
        "report"
    ]
    for item in report["pages"]:
        item["url"] = "https://local.example" + item["path"] + "?key=private-marker"
    async with browser_session() as browser:
        # Verify agents without a JS runtime can still discover the product.
        static = await browser.new_page(java_script_enabled=False)
        await static.goto(url + "?release=" + revision)
        assert await static.locator("main h1").count() == 1
        assert (
            await static.locator("link[rel=canonical]").get_attribute("href")
            == PUBLIC_URL
        )
        metadata = json.loads(
            await static.locator('script[type="application/ld+json"]').text_content()
            or ""
        )
        assert metadata["@context"] == "https://schema.org"
        assert metadata["@type"] == "WebApplication"
        assert metadata["name"] == "AgentReady" and metadata["url"] == PUBLIC_URL
        await static.get_by_role(
            "link", name="Analyze a website with the AgentReady CLI"
        ).wait_for()
        await static.close()
        for width in (1280, 375):
            page = await browser.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(15000)
            errors: list[str] = []
            requests: list[str] = []
            page.on("pageerror", lambda exc, log=errors: log.append(type(exc).__name__))
            page.on(
                "request",
                lambda request, log=requests: (
                    None
                    if request.url == url.rstrip("/") + "/favicon.svg"
                    else log.append(request.resource_type)
                ),
            )
            response = await page.goto(url + "?release=" + revision)
            assert response and response.status == 200
            assert (
                await page.locator('meta[name="revision"]').get_attribute("content")
                == revision
            )
            await page.get_by_label("Website URL").wait_for()
            await page.get_by_text("Is your website ready for AI?").wait_for()
            capture = os.getenv("CAPTURE_PUBLIC") == "1"
            if capture:
                await page.wait_for_timeout(900)
                await page.screenshot(
                    path=f"artifacts/home-{width}.png", full_page=True
                )
            await page.get_by_label("Dark mode").click()
            if capture:
                await page.screenshot(
                    path=f"artifacts/dark-{width}.png", full_page=True
                )
            await page.get_by_label("Light mode").click()
            await page.get_by_text("View demo report").click()
            await page.get_by_role("heading", name="atlas.example").wait_for()
            await page.get_by_label("Compare with").select_option("before")
            await page.get_by_role("heading", name="Regression check").wait_for()
            await page.get_by_label("Compare with").select_option("")
            for kind in ("JSON", "CSV"):
                async with page.expect_download() as event:
                    await page.get_by_role("button", name=kind, exact=True).click()
                download = await event.value
                assert download.suggested_filename.endswith("." + kind.lower())
                assert (await download.path()).stat().st_size > 100
            if width == 1280:
                # Confirm the button invokes print without opening a system dialog.
                await page.evaluate("window.print=()=>{window.didPrint=true}")
                await page.get_by_role("button", name="Print / PDF").click()
                await page.wait_for_function("window.didPrint===true")
                await page.emulate_media(media="print")
                await page.locator(".printSheet").wait_for()
                pdf = await page.pdf(format="A4", print_background=True)
                assert pdf.startswith(b"%PDF") and len(pdf) > 5000
                if capture:
                    Path("artifacts/report.pdf").write_bytes(pdf)
                await page.emulate_media(media="screen")
            if capture:
                await page.wait_for_timeout(1100)
                await page.screenshot(
                    path=f"artifacts/report-{width}.png", full_page=True
                )
            await page.locator(".metric").last.click()
            await page.get_by_text("Worth 50%", exact=False).wait_for()
            await page.get_by_role("button", name="Agent trace").click()
            await page.get_by_text("Answer SHA-256", exact=False).first.wait_for()
            await page.get_by_role("button", name="Site paths").click()
            await page.get_by_label("Filter paths").fill("guide")
            await page.get_by_role("button", name="/guides", exact=True).click()
            assert await page.get_by_label("Page path").input_value() == "1"
            await page.get_by_role("button", name="Checks", exact=True).click()
            await page.locator(".pageBars button").nth(1).click()
            assert await page.get_by_label("Page path").input_value() == "1"
            await page.locator("summary").nth(1).click()
            await page.locator("details").nth(1).locator("li").first.wait_for()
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
            await page.get_by_text("New scan").click()
            field = page.get_by_label("Website URL")
            button = page.get_by_role("button", name="Analyze", exact=True)
            await field.fill("localhost")
            await button.click()
            await page.get_by_role("alert").wait_for()
            await field.fill(TARGET)
            pattern = "**/v1/analyze"

            async def stalled(route):
                await asyncio.sleep(1)
                await route.abort()

            await page.route(pattern, stalled)
            await button.click()
            await page.get_by_text("Cancel").click()
            await page.unroute_all(behavior="wait")

            async def throttled(route):
                await route.fulfill(
                    status=429, headers={"Access-Control-Allow-Origin": "*"}
                )

            await page.route(pattern, throttled)
            await button.click()
            await page.get_by_text("Scan limit", exact=False).wait_for()
            await page.unroute(pattern)
            # Exercise history on two fixture streams before any real network scan.
            fixtures = json.loads(Path("web/app/demo.json").read_text(encoding="utf-8"))

            # Simulate revision skew and a compatible API with no real provider.
            versions = iter(["old", "1"])

            async def capability(route, request, versions=versions):
                await route.fulfill(
                    headers={
                        "Access-Control-Allow-Origin": "*",
                        "Access-Control-Expose-Headers": "X-AgentReady-AI",
                        "X-AgentReady-AI": next(versions),
                    },
                    json={"configured": True, "model": "fixture"},
                )

            await page.route("**/v1/ai/status", capability)
            await page.route("**/v1/ai/analyze", throttled)

            async def fixture(route, request, fixtures=fixtures):
                sample = fixtures.pop()
                sample["id"] = "fixture-" + sample["id"]
                sample["ai_token"] = "fixture"
                await route.fulfill(
                    status=200,
                    headers={"Access-Control-Allow-Origin": "*"},
                    body=json.dumps({"stage": "complete", "scan": sample}) + "\n",
                )

            await page.route(pattern, fixture)
            for i in range(2):
                await button.click()
                await page.get_by_text("Live analysis", exact=False).wait_for()
                audit = page.get_by_role("button", name="Run AI audit", exact=True)
                if not i:
                    await page.get_by_text(
                        "AI assistance unavailable", exact=False
                    ).wait_for()
                    assert not await audit.count()
                    await page.get_by_text("New scan").click()
                else:
                    await audit.click()
                    await page.get_by_text(
                        "AI allowance reached", exact=False
                    ).wait_for()
            await page.unroute("**/v1/ai/analyze")
            await page.unroute("**/v1/ai/status")
            await page.route("**/v1/ai/status", throttled)
            await page.get_by_label("Scan history").select_option("fixture-before")
            await page.get_by_text("AI assistance unavailable", exact=False).wait_for()
            await page.unroute("**/v1/ai/status")
            await page.get_by_text("New scan").click()
            await page.get_by_role("button", name="History", exact=True).click()
            await page.get_by_text("Clear history", exact=True).click()
            assert not await page.get_by_role(
                "button", name="History", exact=True
            ).count()
            await page.unroute(pattern)
            await field.fill(TARGET)
            if url == PUBLIC_URL and width == 1280:
                await button.click()
                await page.get_by_role("status").wait_for()
                if capture:
                    await page.screenshot(path="artifacts/scan.png", full_page=True)
                await page.get_by_text("Live analysis", exact=False).wait_for(
                    timeout=125000
                )
                await page.get_by_role(
                    "heading", name="sreeram0343.github.io"
                ).wait_for()
                if capture:
                    await page.wait_for_timeout(1100)
                    await page.screenshot(path="artifacts/live.png", full_page=True)
            await page.get_by_label("AgentReady home").click()
            assert not errors
            await page.close()
            print(f"Verified {width}px, release {revision}")


async def check_ai_status_contract() -> None:
    """Assert the live public backend exposes the minimal /v1/ai/status contract."""
    import httpx

    status_url = "https://agentready-scanner-ot4y.onrender.com/v1/ai/status"
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.get(status_url)
    assert resp.status_code == 200, f"/v1/ai/status returned {resp.status_code}"
    assert resp.headers.get("X-AgentReady-AI") == "1"
    payload = resp.json()
    assert set(payload.keys()) == {"configured", "model"}, (
        f"Unexpected /v1/ai/status keys: {sorted(payload.keys())}"
    )
    assert isinstance(payload["configured"], bool)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--revision", default="local")
    args = parser.parse_args()
    if args.live:
        asyncio.run(verify(PUBLIC_URL, args.revision))
        asyncio.run(check_ai_status_contract())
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
