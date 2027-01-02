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


def test_active_panel_isolated_and_bounded() -> None:
    async def run() -> None:
        async with browser_session() as browser:
            for extra, expected in [
                ("", "disclosure_revealed"),
                ('form="purchase"', "no_eligible_control"),
                ("disabled", "no_eligible_control"),
            ]:
                html = f"""<form id="purchase"></form>
                <button {extra} aria-expanded="false" aria-controls="info">More</button>
                <section id="info" hidden>New evidence</section>
                <script>
                document.querySelector('button').onclick = function() {{
                    this.setAttribute('aria-expanded','true');
                    document.querySelector('section').hidden=false;
                    fetch('/write', {{method:'POST'}});
                }}
                </script>"""
                outcomes = []
                page = await replay(
                    browser,
                    Document(URL, html.encode(), "utf-8"),
                    {},
                    10000,
                    interaction=outcomes.append,
                )
                assert outcomes == [expected]
                assert "New evidence" not in page.passages
                assert not browser.contexts

    asyncio.run(run())


def test_tab_requires_visible_panel_and_selected_state() -> None:
    async def run() -> None:
        async with browser_session() as browser:
            for state, expected in [
                ("true", "tab_revealed"),
                ("false", "change_unverified"),
            ]:
                html = f"""<nav><button aria-controls="other" aria-expanded="false">Menu</button></nav>
                <div hidden id="other">Navigation</div>
                <main><button role="tab" aria-selected="false" aria-controls="info">Details</button>
                <section hidden id="info" role="tabpanel">Information</section></main>
                <script>
                document.querySelector('main button').onclick = function() {{
                    this.setAttribute('aria-selected','{state}');
                    document.querySelector('section').hidden=false;
                }}
                </script>"""
                outcomes = []
                await replay(
                    browser,
                    Document(URL, html.encode(), "utf-8"),
                    {},
                    10000,
                    interaction=outcomes.append,
                )
                assert outcomes == [expected]

    asyncio.run(run())


def test_probe_loads_only_local_css(
    site: "Site", monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "agentready.evaluation.navigation.browser_session",
        lambda **kw: browser_session(),
    )
    site.routes.update(
        {
            "/": """<link rel="stylesheet" href="https://external.example/foreign.css">
        <link rel="stylesheet" href="/page.css">
        <main><button role="tab" aria-selected="false" aria-controls="info">Details</button>
        <section class="closed" role="tabpanel" id="info">Details</section></main>
        <script>document.querySelector("button").onclick=function(){
          document.getElementById("info").classList.remove("closed");
          this.setAttribute("aria-selected","true");
          fetch("/forbidden", {method:"POST"});
        }</script>""",
            "/page.css": httpx.Response(
                200,
                headers={"content-type": "text/css"},
                text='@import "/more.css"; .closed{display:none}',
            ),
        }
    )

    async def run():
        async with Fetcher(
            Settings(_env_file=None, max_pages=1, render_pages=1)
        ) as client:
            return await crawl(URL, client, probe=True)

    report = asyncio.run(run())
    assert report.interactive_outcome == "tab_revealed"
    assert site.calls == ["/robots.txt", "/", "/page.css"]


@pytest.mark.parametrize("status", [200, 302, 429])
def test_one_read_only_json_request(
    site: "Site", monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    monkeypatch.setattr(
        "agentready.evaluation.navigation.browser_session",
        lambda **kw: browser_session(),
    )
    site.routes.update(
        {
            "/": httpx.Response(
                200,
                headers={"content-type": "text/html", "set-cookie": "session=test"},
                text="""<button aria-expanded="false" aria-controls="info">Show</button>
        <section id="info" hidden></section>
        <script>
        document.querySelector('button').onclick=async function(){
            fetch("/data", {method:"POST"}).catch(()=>{});
            fetch("/other").catch(()=>{});
            const value=await (await fetch('/data')).json();
            this.setAttribute('aria-expanded','true');
            document.querySelector('section').textContent=value.name;
            document.querySelector('section').hidden=false;
            fetch("/data").catch(()=>{});
        }
        </script>""",
            ),
            "/data": httpx.Response(
                status, headers={"location": "/other"}, json={"name": "private-marker"}
            ),
        }
    )
    original = site.handle

    async def inspect(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        if request.url.path == "/data":
            assert "cookie" not in request.headers
        return await original(request)

    monkeypatch.setattr(site, "handle", inspect)

    async def run():
        async with Fetcher(
            Settings(_env_file=None, max_pages=1, render_pages=1)
        ) as client:
            return await crawl(URL, client, probe=True, data_path="/data")

    result = asyncio.run(run())
    assert result.json_read == ("fetched" if status == 200 else "unavailable")
    assert (result.interactive_outcome == "disclosure_revealed") == (status == 200)
    assert "private-marker" not in result.model_dump_json()
    assert site.calls == ["/robots.txt", "/", "/data"]


@pytest.mark.parametrize(
    "path",
    ["//other.example/api", "/../api", "/api?delete=1", "https://other.example/api"],
)
def test_invalid_json_path_precedes_network(path: str, site: "Site") -> None:
    async def run():
        async with Fetcher(Settings(_env_file=None)) as client:
            await crawl(URL, client, probe=True, data_path=path)

    with pytest.raises(ValueError):
        asyncio.run(run())
    assert not site.calls


def test_pending_json_hydration() -> None:
    async def run():
        async def read():
            await asyncio.sleep(0.8)
            return b'{"name":"Late arrival"}'

        async with browser_session() as browser:
            doc = Document(
                URL,
                b"""<main>Skeleton</main><script>
            fetch('/catalog').then(r=>r.json()).then(d=>document.querySelector('main').textContent=d.name)
            </script>""",
                "utf-8",
            )
            return await replay(
                browser, doc, {}, 10000, json_request=(URL + "catalog", read)
            )

    assert asyncio.run(run()).passages == ["Late arrival"]
