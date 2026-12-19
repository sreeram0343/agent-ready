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
    assert site.calls == ["/robots.txt", "/", "/a", "/b", "/c", "/d", "/e"]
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
    assert site.calls == ["/robots.txt", "/", "/a"]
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
    assert site.calls == ["/robots.txt", "/", "/hidden/open"]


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
    assert site.calls == ["/robots.txt", "/", "/landing"]
