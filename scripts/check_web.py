"""Exercise a built local dashboard on wide and narrow screens."""

import asyncio
import os

from agentready.evaluation.navigation import browser_session


async def check() -> None:
    """Verify the example report and interaction with the history selector."""
    url = os.getenv("DASHBOARD_URL", "http://127.0.0.1:3000")
    async with browser_session() as browser:
        for width in (1280, 375):
            page = await browser.new_page(viewport={"width": width, "height": 900})
            await page.goto(url)
            await page.get_by_text("Connect API", exact=True).click()
            await page.get_by_label("API token").wait_for()
            await page.get_by_text("Cancel", exact=True).click()
            assert await page.locator("h1").inner_text() == "atlas.example"
            if width == 1280 and os.getenv("CAPTURE_DEMO") == "1":
                await page.get_by_text("Offline demo", exact=True).wait_for()
                await page.screenshot(path="docs/dashboard.png", full_page=True)
            await page.locator("details").nth(1).locator("summary").click()
            await page.locator("details").nth(1).locator("li").first.wait_for()
            await page.get_by_label("Dark mode").click()
            await page.get_by_label("Light mode").click()
            await page.locator(".metric").first.click()
            await page.get_by_text("Worth 50%", exact=False).wait_for()
            await page.locator(".pageBars button").nth(1).click()
            assert await page.get_by_label("Page path").input_value() == "1"
            await page.get_by_label("Page path").select_option("1")
            await page.get_by_label("Scan history").select_option("before")
            await page.get_by_text("No comparison").wait_for()
            assert await page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth"
            )
            await page.close()
            print(f"Dashboard passed at {width}px")


if __name__ == "__main__":
    asyncio.run(check())
