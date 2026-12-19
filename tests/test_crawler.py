"""Integration tests for crawl ordering, policies and budgets."""

import asyncio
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
