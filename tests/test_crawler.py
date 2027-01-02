"""Integration tests for crawl ordering, policies and budgets."""

import asyncio
import subprocess
import sys
from typing import TYPE_CHECKING

import httpx
import pytest

from agentready.analyzer.crawler import CrawlReport, crawl
from agentready.analyzer.fetcher import Fetcher
from agentready.core.config import Settings
from agentready.core.exceptions import WebsiteFetchError

if TYPE_CHECKING:
    from conftest import Site

URL = "https://site.example/"


def links(*paths: str) -> str:
    return "".join(f'<a href="{path}">go</a>' for path in paths)


async def scan(limit: int = 10, width: int = 2) -> CrawlReport:
    async with Fetcher(Settings(max_pages=limit, max_concurrency=width)) as client:
        return await crawl(URL, client)


def test_bfs_and_concurrency(site: "Site") -> None:
    site.routes.update(
        {
            "/": links("/a", "/b", "/c"),
            "/a": links("/d"),
            "/b": links("/e"),
            "/c": links("/"),
            "/d": "D",
            "/e": "E",
        }
    )
    report = asyncio.run(scan())
    assert site.calls == [
        "/robots.txt",
        "/",
        "/sitemap.xml",
        "/a",
        "/b",
        "/c",
        "/d",
        "/e",
    ]
    assert site.peak == 2
    assert report.succeeded == report.attempted == 6
    assert report.duplicates == 1


def test_failure_consumes_budget(site: "Site") -> None:
    site.routes.update(
        {"/": links("/bad", "/ok", "/extra"), "/bad": 500, "/ok": "<title>Good</title>"}
    )
    report = asyncio.run(scan(3, 1))
    assert site.peak == 1
    assert report.attempted == 3
    assert report.failed == 1
    assert report.failures[0].status == 500
    assert report.pages[-1].title == "Good"
    assert "/extra" not in site.calls


def test_normalization_and_origin(site: "Site") -> None:
    site.routes.update(
        {
            "/": links(
                "/a#x",
                "https://SITE.EXAMPLE:443/a",
                "/a#y",
                "//other.example/",
                "http://site.example/",
                "https://site.example:8443/",
                "/a/../a",
            ),
            "/a": "A",
        }
    )
    report = asyncio.run(scan())
    assert site.calls == ["/robots.txt", "/", "/sitemap.xml", "/a"]
    assert report.blocked == report.duplicates == 3


def test_robots_agent_and_wildcards(site: "Site") -> None:
    site.routes.update(
        {
            "/robots.txt": "User-agent: AgentReady\nDisallow: /hidden*\nAllow: /hidden/open",
            "/": links("/hidden/a", "/hidden/open"),
            "/hidden/open": "ok",
        }
    )
    report = asyncio.run(scan())
    assert report.blocked == 1
    assert site.calls == ["/robots.txt", "/", "/sitemap.xml", "/hidden/open"]


@pytest.mark.parametrize(
    "target", ["/private", "https://other.example/path", "http://site.example/path"]
)
def test_redirect_policy(site: "Site", target: str) -> None:
    site.routes.update(
        {
            "/robots.txt": "User-agent: *\nDisallow: /private",
            "/": httpx.Response(301, headers={"location": target}),
        }
    )
    report = asyncio.run(scan())
    assert report.failed == report.blocked == 1
    assert site.calls == ["/robots.txt", "/"]


@pytest.mark.parametrize("status", [403, 429, 500])
def test_unavailable_robots(site: "Site", status: int) -> None:
    site.routes["/robots.txt"] = status
    with pytest.raises(WebsiteFetchError, match="robots"):
        asyncio.run(scan())
    assert site.calls == ["/robots.txt"]


def test_disallowed_seed(site: "Site") -> None:
    site.routes["/robots.txt"] = "User-agent: *\nDisallow: /"
    report = asyncio.run(scan())
    assert report.blocked == 1
    assert report.attempted == 0


def test_crawl_delay(site: "Site") -> None:
    site.routes.update(
        {
            "/robots.txt": "User-agent: *\nCrawl-delay: 0.01",
            "/": links("/a", "/b"),
            "/a": "A",
            "/b": "B",
        }
    )
    assert asyncio.run(scan()).succeeded == 3
    assert site.peak == 1


def test_redirect_alias(site: "Site") -> None:
    site.routes.update(
        {
            "/": httpx.Response(302, headers={"location": "/landing"}),
            "/landing": links("/", "/landing"),
        }
    )
    report = asyncio.run(scan())
    assert report.pages[0].url == URL + "landing"
    assert report.duplicates == 2
    assert site.calls == ["/robots.txt", "/", "/landing", "/sitemap.xml"]


def xml(body: str) -> httpx.Response:
    return httpx.Response(200, text=body, headers={"content-type": "application/xml"})


def test_sitemap_indexes_and_policy(site: "Site") -> None:
    site.routes.update(
        {
            "/robots.txt": "User-agent: *\nDisallow: /deny\nSitemap: https://site.example/index.xml",
            "/": links("/a"),
            "/index.xml": xml(
                "<sitemapindex><sitemap><loc>/child.xml</loc></sitemap><sitemap><loc>/index.xml</loc></sitemap></sitemapindex>"
            ),
            "/child.xml": xml(
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>/a#again</loc></url><url><loc>/orphan</loc></url><url><loc>/deny</loc></url><url><loc>https://other.example/</loc></url></urlset>'
            ),
            "/a": links("/deep"),
            "/deep": "ok",
            "/orphan": "ok",
        }
    )
    report = asyncio.run(scan())
    assert report.sitemap and report.sitemap.parsed == 2
    assert report.sitemap.entries == 4
    assert site.calls == [
        "/robots.txt",
        "/",
        "/index.xml",
        "/child.xml",
        "/a",
        "/orphan",
        "/deep",
    ]
    assert (
        report.discovered,
        report.attempted,
        report.succeeded,
        report.skipped,
        report.failed,
    ) == (6, 4, 4, 2, 0)
    assert report.duplicates == 1
    assert report.stop_reason == "frontier_exhausted"


@pytest.mark.parametrize(
    "body",
    [
        "<broken",
        '<!DOCTYPE urlset [<!ENTITY x "hidden">]><urlset><url><loc>&x;</loc></url></urlset>',
    ],
)
def test_bad_map_preserves_links(site: "Site", body: str) -> None:
    site.routes.update({"/": links("/a"), "/a": "ok", "/sitemap.xml": xml(body)})
    result = asyncio.run(scan())
    assert result.succeeded == 2 and result.warnings == ["invalid_sitemap"]


def test_fallback_and_restricted_map_redirect(site: "Site") -> None:
    site.routes.update(
        {
            "/": "ok",
            "/sitemap.xml": httpx.Response(
                302, headers={"location": "http://169.254.169.254/"}
            ),
        }
    )
    result = asyncio.run(scan())
    assert result.succeeded == 1 and result.warnings == ["sitemap_unavailable"]
    assert site.calls == ["/robots.txt", "/", "/sitemap.xml"]


def test_rate_limit_stops_pending_work(site: "Site") -> None:
    site.routes.update({"/": links("/busy", "/next"), "/busy": 429})
    result = asyncio.run(scan(width=1))
    assert result.stop_reason == "rate_limited"
    assert result.failed == result.skipped == result.succeeded == 1
    assert result.urls[-1].reason == "rate_limited"


def test_partial_batch_deadline(site: "Site", monkeypatch: pytest.MonkeyPatch) -> None:
    site.routes.update({"/": links("/fast", "/slow"), "/fast": links("/next")})
    original = site.handle

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/slow":
            await asyncio.sleep(10)
        return await original(request)

    monkeypatch.setattr(site, "handle", handle)

    async def run() -> CrawlReport:
        async with Fetcher(Settings(max_pages=None)) as client:
            return await crawl(URL, client, timeout=0.5)

    result = asyncio.run(run())
    assert result.stop_reason == "deadline"
    assert (result.succeeded, result.failed, result.skipped) == (2, 1, 1)
    assert result.failures[0].reason == "deadline"


@pytest.mark.parametrize("status", [401, 403])
def test_denied_seed_halts_before_sitemap(site: "Site", status: int) -> None:
    site.routes["/"] = status
    report = asyncio.run(scan())
    assert site.calls == ["/robots.txt", "/"]
    assert report.stop_reason == "access_restricted"
    assert report.failed == 1 and report.failures[0].status == status


def test_challenge_not_rendered_or_followed(site: "Site") -> None:
    site.routes["/"] = (
        '<title>Verify you are human</title><script src="/check.js"></script>'
        + links("/another")
    )

    async def run() -> CrawlReport:
        async with Fetcher(Settings(render_pages=1, check_llms=True)) as client:
            return await crawl(URL, client)

    report = asyncio.run(run())
    assert site.calls == ["/robots.txt", "/"]
    assert report.stop_reason == "access_restricted"
    assert not report.pages and report.failures[0].reason == "access_restricted"


def test_later_denial_keeps_evidence_and_stops_retry(site: "Site") -> None:
    site.routes.update({"/": links("/login", "/next"), "/login": 403})
    report = asyncio.run(scan(width=1))
    assert report.stop_reason == "access_restricted"
    assert report.succeeded == report.failed == report.skipped == 1
    assert report.urls[-1].reason == "access_restricted"
    assert report.retries == 0


def test_sibling_redirect_is_not_a_failure(site: "Site") -> None:
    site.routes.update(
        {
            "/": links("/go", "/landing"),
            "/go": httpx.Response(302, headers={"location": "/landing"}),
            "/landing": "<h1>Page</h1>",
        }
    )
    report = asyncio.run(scan(width=2))
    assert site.calls.count("/landing") == 1
    assert report.attempted == 3 and report.succeeded == 2 and report.failed == 0
    assert report.urls[1].outcome == "redirected"
    assert report.urls[1].reason == "redirect_alias"


def test_transient_failure_after_redirect_retries_chain(
    site: "Site", monkeypatch: pytest.MonkeyPatch
) -> None:
    site.routes.update(
        {
            "/": httpx.Response(302, headers={"location": "/landing"}),
            "/landing": "<h1>Page</h1>",
        }
    )
    original = site.handle

    async def once(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/landing" and "/landing" not in site.calls:
            site.calls.append("/landing")
            return httpx.Response(503)
        return await original(request)

    monkeypatch.setattr(site, "handle", once)
    report = asyncio.run(scan())
    assert site.calls.count("/landing") == 2
    assert report.retries == report.succeeded == report.attempted == 1
    assert not report.duplicates and not report.failed


def test_large_sitemap_index_is_bounded(site: "Site") -> None:
    site.routes["/"] = "ok"
    entries = ["<sitemap><loc>/0.xml</loc></sitemap>"] * 200
    for index in range(30):
        entries.append(f"<sitemap><loc>/{index}.xml</loc></sitemap>")
        site.routes[f"/{index}.xml"] = 404
    site.routes["/sitemap.xml"] = xml(
        "<sitemapindex>" + "".join(entries) + "</sitemapindex>"
    )
    report = asyncio.run(scan())
    assert len([url for url in site.calls if url.endswith(".xml")]) == 16
    assert report.warnings == ["sitemap_limit"]
    assert report.succeeded == 1


def test_static_api_skips_browser_import() -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import agentready.public, sys; assert 'playwright' not in sys.modules",
        ],
        check=True,
    )


def test_reserve_sibling_bytes_before_fetch(
    site: "Site", monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = links("/a", "/b")
    monkeypatch.setattr(
        "agentready.analyzer.crawler.MAX_PAGE_BYTES_TOTAL", 2_000_000 + len(seed)
    )
    site.routes.update({"/": seed, "/a": "A", "/b": "B"})
    report = asyncio.run(scan())
    assert report.stop_reason == "response_size_limit"
    assert report.attempted == 2
    assert "/a" in site.calls and "/b" not in site.calls


def test_deadline_prioritizes_study_targets_without_page_cap(site: "Site") -> None:
    paths = [f"/archive/{i}" for i in range(199)]
    site.routes.update({path: "archive" for path in paths})
    site.routes["/"] = (
        "<title>University admissions</title><h1>University</h1><p>Students explore courses and degree programs at the university.</p>"
        + links(*paths)
        + '<a href="/study/101">Courses</a><a href="/study/admissions">Apply</a>'
    )
    site.routes["/study/101"] = "Course: Computer Science"
    site.routes["/study/admissions"] = "Admission requirements: High school diploma"

    async def run() -> CrawlReport:
        async with Fetcher(Settings(_env_file=None, max_concurrency=2)) as client:
            return await crawl(URL, client, timeout=5)

    result = asyncio.run(run())
    assert result.sitemap and result.sitemap.missing == 1
    assert result.discovered == 202
    assert site.calls[3:5] == ["/study/101", "/study/admissions"]


def test_price_cards_outrank_navigation_and_duplicate_images(site: "Site") -> None:
    site.routes.update(
        {
            "/": links("/shop", "/topics")
            + '<li><a href="/p"><img></a><h3><a href="/p">Notebook</a></h3><span>$17</span></li><article><h2><a href="/q">Lens</a></h2>89 EUR</article>',
            "/p": "Notebook",
            "/q": "Lens",
        }
    )
    result = asyncio.run(scan(limit=3))
    assert site.calls[-2:] == ["/p", "/q"]
    assert result.duplicates == 1
