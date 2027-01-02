"""Browser replay uses a synthetic local document and no live destinations."""

import asyncio
from typing import TYPE_CHECKING

import httpx
import pytest

from agentready.analyzer.crawler import crawl
from agentready.analyzer.fetcher import Document, Fetcher
from agentready.analyzer.render import replay
from agentready.core.config import Settings
from agentready.evaluation.navigation import browser_session

if TYPE_CHECKING:
    from conftest import Site

URL = "https://site.example/"


def test_offline_render() -> None:
    async def run():
        async with browser_session() as browser:
            html = b'<div id="app"></div><script src="/app.js"></script><script>fetch("/api").then(()=>document.title="network")</script>'
            doc = Document(URL, html, "utf-8")
            return await replay(
                browser,
                doc,
                {
                    URL
                    + "app.js": b'document.querySelector("#app").innerHTML="<h1>Rendered</h1><a href=/help>Help</a>"'
                },
                10000,
            )

    page = asyncio.run(run())
    assert page.passages == ["Rendered", "Help"]
    assert page.title is None
    assert page.links[0].url == URL + "help"


def test_script_cache_and_render_discovery(
    site: "Site", monkeypatch: pytest.MonkeyPatch
) -> None:
    # Trusted inline fixtures work in CI environments without a Chromium sandbox.
    monkeypatch.setattr(
        "agentready.evaluation.navigation.browser_session",
        lambda **kw: browser_session(),
    )
    site.routes.update(
        {
            "/": '<script src="/main.js"></script>',
            "/more": '<script src="/main.js"></script>',
            "/main.js": httpx.Response(
                200,
                headers={"content-type": "text/javascript"},
                text='document.body.innerHTML="<a href=/more>More</a>"'.replace(
                    "document.body", "document.documentElement"
                ),
            ),
        }
    )

    async def run():
        async with Fetcher(Settings(render_pages=2, max_pages=2)) as fetcher:
            return await crawl(URL, fetcher)

    result = asyncio.run(run())
    assert result.succeeded == 2
    assert site.calls.count("/main.js") == 1
    assert result.pages[0].static_chars == 0


def test_section_sampling_and_retry(
    site: "Site", monkeypatch: pytest.MonkeyPatch
) -> None:
    site.routes.update(
        {
            "/": '<a href="/docs/a">A</a><a href="/docs/b">B</a><a href="/jobs/c">C</a>',
            "/docs/a": "ok",
            "/jobs/c": "ok",
        }
    )
    original = site.handle

    async def transient(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/docs/a" and "/docs/a" not in site.calls:
            site.calls.append("/docs/a")
            return httpx.Response(502)
        return await original(request)

    monkeypatch.setattr(site, "handle", transient)

    async def run():
        async with Fetcher(Settings(max_pages=3)) as fetcher:
            return await crawl(URL, fetcher)

    result = asyncio.run(run())
    assert [p.url for p in result.pages] == [URL, URL + "docs/a", URL + "jobs/c"]
    assert result.retries == 1 and result.attempted == 3


def test_delayed_hydration_and_secondary_mutation() -> None:
    async def run():
        async with browser_session() as browser:
            doc = Document(
                URL,
                b"""<main aria-busy="true">Loading...</main>
                <script>
                const root = document.querySelector("main");
                setTimeout(() => {
                  root.textContent = "Working";
                  root.removeAttribute("aria-busy");
                  setTimeout(() => root.innerHTML = "<h1>Ready</h1><a href='/go'>Go</a>", 200);
                }, 700);
                </script>""",
                "utf-8",
            )
            return await replay(browser, doc, {}, 10000)

    page = asyncio.run(run())
    assert page.passages == ["Ready", "Go"]
    assert page.links[0].url == URL + "go"


def test_click_between_hydrated_pages(
    site: "Site", monkeypatch: pytest.MonkeyPatch
) -> None:
    launches = []

    def launch(**kwargs):
        launches.append(kwargs)
        return browser_session()

    monkeypatch.setattr("agentready.evaluation.navigation.browser_session", launch)
    site.routes.update(
        {
            "/": """<main></main><script>document.querySelector('main').innerHTML='<a href="/course" aria-label="Study">Go</a>'</script>""",
            "/course": """<main></main><script>document.querySelector('main').innerHTML='<h1>Study options<a href="#study">#</a></h1>'</script>""",
        }
    )

    async def run():
        async with Fetcher(
            Settings(_env_file=None, render_pages=2, max_pages=2)
        ) as client:
            return await crawl(URL, client)

    result = asyncio.run(run())
    assert result.browser_outcome == "success"
    assert launches == [{"sandbox": True}]
    assert site.calls.count("/course") == 1
    assert "innerHTML" not in result.model_dump_json()
