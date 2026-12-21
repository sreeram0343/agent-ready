"""Public boundary and stream integration with offline HTTP fixtures."""

import asyncio
import json
from typing import TYPE_CHECKING

import httpx
import pytest

from agentready.core.config import Settings
from agentready.public import create_public_app

if TYPE_CHECKING:
    from conftest import Site

pytestmark = pytest.mark.anyio
ORIGIN = "https://app.example"
TARGET = {"url": "https://site.example/"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def client():
    app = create_public_app(
        Settings(public_origins=ORIGIN, scans_per_minute=6, max_pages=10)
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://test",
        headers={"Origin": ORIGIN},
    ) as session:
        yield session


async def test_live_events(client: httpx.AsyncClient, site: "Site") -> None:
    site.routes.update(
        {
            "/": '<title>private-marker</title><a href="/go">Go</a>',
            "/go": '<a href="/next">Next</a>',
            "/next": "<title>Next</title>",
        }
    )
    response = await client.post("/v1/analyze", json=TARGET)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert "private-marker" not in response.text
    events = [json.loads(line) for line in response.text.splitlines()]
    assert [event["stage"] for event in events] == [
        "checking_policy",
        "policy_checked",
    ] + ["downloaded", "parsed"] * 3 + [
        "scoring",
        "classified",
        "task_checked",
        "verified",
        "complete",
    ]
    report = events[-1]["scan"]["report"]
    assert report["attempted"] == 3 and report["pages"][0]["score"]["findings"]
    assert site.calls == ["/robots.txt", "/", "/sitemap.xml", "/go", "/next"]


async def test_immediate_worker_preserves_progress(client, site, monkeypatch) -> None:
    """Reproduce a worker that finishes before the loop processes its callbacks."""
    original = asyncio.to_thread

    async def immediate(function, *args, **kwargs):
        if function.__name__ == "summarize":
            return function(*args, **kwargs)
        return await original(function, *args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", immediate)
    site.routes["/"] = "<h1>Library</h1>"
    response = await client.post("/v1/analyze", json=TARGET)
    stages = [json.loads(line)["stage"] for line in response.text.splitlines()]
    assert stages[-2:] == ["verified", "complete"]


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1",
        "http://[::1]",
        "https://localhost",
        "http://169.254.169.254",
        "ftp://site.example",
        "https://site.example:9999",
        "https://u:p@site.example",
        "https://site.example/?key=x",
        "https://a.internal",
    ],
)
async def test_rejected_targets(
    client: httpx.AsyncClient, site: "Site", url: str
) -> None:
    assert (await client.post("/v1/analyze", json={"url": url})).status_code == 422
    assert not site.calls


async def test_isolation(client: httpx.AsyncClient, site: "Site") -> None:
    assert (await client.get("/health/live")).status_code == 200
    for path in ("/scans", "/docs", "/openapi.json"):
        assert (await client.get(path)).status_code == 404
    assert (
        await client.post(
            "/v1/analyze", json=TARGET, headers={"Origin": "https://untrusted.example"}
        )
    ).status_code == 403
    assert (
        await client.post("/v1/analyze", json={"url": "x" * 8193})
    ).status_code == 413
    assert (await client.post("/v1/analyze", content="x")).status_code == 415
    assert not site.calls


async def test_cooldown(client: httpx.AsyncClient, site: "Site") -> None:
    site.routes["/robots.txt"] = 503
    for _ in range(2):
        response = await client.post("/v1/analyze", json=TARGET)
        assert json.loads(response.text.splitlines()[-1])["stage"] == "error"
    response = await client.post("/v1/analyze", json=TARGET)
    assert response.status_code == 429 and "retry-after" in response.headers


async def test_redirect_blocked(client: httpx.AsyncClient, site: "Site") -> None:
    site.routes["/"] = httpx.Response(302, headers={"location": "http://127.0.0.1"})
    response = await client.post("/v1/analyze", json=TARGET)
    assert json.loads(response.text.splitlines()[-1])["stage"] == "error"
    assert site.calls == ["/robots.txt", "/"]


@pytest.mark.parametrize(
    ("budget", "count", "reason"),
    [("unlimited", 12, "frontier_exhausted"), ("4", 4, "page_limit")],
)
async def test_configured_coverage(
    site: "Site", budget: str, count: int, reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAX_PAGES", budget)
    app = create_public_app(Settings(_env_file=None, public_origins=ORIGIN))
    site.routes["/"] = "".join(
        f'<a href="/{i}?token=private-marker">link</a>' for i in range(11)
    )
    site.routes.update({f"/{i}": "ok" for i in range(11)})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://test",
        headers={"Origin": ORIGIN},
    ) as session:
        response = await session.post("/v1/analyze", json=TARGET)
    assert "private-marker" not in response.text
    report = json.loads(response.text.splitlines()[-1])["scan"]["report"]
    assert report["attempted"] == report["succeeded"] == count
    assert report["discovered"] == 12 and report["skipped"] == 12 - count
    assert report["stop_reason"] == reason


async def test_overlap_denied_until_stream_finishes(
    client: httpx.AsyncClient, site: "Site", monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()
    original = site.handle

    async def hold(req: httpx.Request) -> httpx.Response:
        entered.set()
        await release.wait()
        return await original(req)

    monkeypatch.setattr(site, "handle", hold)
    site.routes["/"] = "ok"
    first = asyncio.create_task(client.post("/v1/analyze", json=TARGET))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        assert (await client.post("/v1/analyze", json=TARGET)).status_code == 429
    finally:
        release.set()
    response = await first
    scan = json.loads(response.text.splitlines()[-1])["scan"]
    assert response.headers["x-request-id"] == scan["id"]
    assert (await client.post("/v1/analyze", json=TARGET)).status_code == 200


async def test_public_isolation_and_markdown(
    site: "Site", monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_public_app(
        Settings(_env_file=None, public_origins=ORIGIN, render_pages=2, check_llms=True)
    )
    site.routes.update(
        {
            "/": '<h1>Guide</h1><script src="/app.js"></script>',
            "/llms.txt": httpx.Response(
                200, text="# Guide", headers={"content-type": "text/markdown"}
            ),
        }
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://test",
        headers={"Origin": ORIGIN},
    ) as session:
        response = await session.post("/v1/analyze", json=TARGET)
    assert "/app.js" not in site.calls
    report = json.loads(response.text.splitlines()[-1])["scan"]["report"]
    assert any(
        c["category"] == "llms.txt" and c["evidence"] == "markdown_heading"
        for c in report["evaluation"]["checks"]
    )
