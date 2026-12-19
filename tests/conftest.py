"""Offline sites for crawls and CLI integration tests."""

import asyncio

import httpx
import pytest


class Site:
    """Track actual requests and overlapping work inside HTTPX."""

    def __init__(self) -> None:
        self.routes: dict[str, str | int | httpx.Response] = {
            "/robots.txt": 404,
            "/sitemap.xml": 404,
        }
        self.calls: list[str] = []
        self.active = self.peak = 0

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0)
        self.active -= 1
        result = self.routes[path]
        if isinstance(result, httpx.Response):
            return result
        if isinstance(result, int):
            return httpx.Response(result)
        media = "text/plain" if path == "/robots.txt" else "text/html"
        return httpx.Response(200, headers={"content-type": media}, text=result)


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Site:
    site = Site()
    monkeypatch.setattr(
        "agentready.analyzer.fetcher.PublicTransport",
        lambda: httpx.MockTransport(site.handle),
    )
    return site
