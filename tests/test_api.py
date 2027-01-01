"""Exercise scans through ASGI, mocked websites and a real temporary schema."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import token_hex
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from agentready import storage
from agentready.api import create_app
from agentready.core.config import Settings

if TYPE_CHECKING:
    from conftest import Site


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=SecretStr(f"sqlite:///{tmp_path / 'api.db'}"),
        api_token=SecretStr(token_hex(32)),
        approved_origins="https://site.example",
        max_pages=2,
    )


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@asynccontextmanager
async def connect(settings: Settings) -> AsyncIterator[AsyncClient]:
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as session,
    ):
        yield session


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[AsyncClient]:
    engine = storage.database(settings)
    storage.metadata.create_all(engine)
    engine.dispose()
    async with connect(settings) as session:
        session.headers["Authorization"] = (
            "Bearer " + settings.api_token.get_secret_value()
        )
        yield session


async def test_lifecycle(client: AsyncClient, site: "Site") -> None:
    site.routes.update(
        {
            "/": '<a href="/help?q=private-marker">Go</a><title>private-marker</title>',
            "/help": 503,
        }
    )
    response = await client.post("/scans", json={"url": "https://SITE.example:443"})
    assert response.status_code == 201
    data = response.json()
    assert data["report"]["failed"] == 1
    assert data["report"]["pages"][0]["score"]["findings"]
    assert "private-marker" not in response.text
    assert (await client.get("/scans/" + data["id"])).json() == data
    assert (await client.get("/scans")).json() == [
        {k: v for k, v in data.items() if k != "report"}
    ]
    assert (await client.get("/scans?offset=1")).json() == []
    assert (await client.get("/scans/" + str(uuid4()))).status_code == 404
    assert (await client.get("/scans?limit=101")).status_code == 422


async def test_auth(client: AsyncClient) -> None:
    client.headers.clear()
    assert (await client.post("/jobs", json={})).status_code == 401
    assert (await client.get("/health/live")).status_code == 200
    assert (await client.get("/health/ready")).status_code == 200
    assert (await client.get("/scans")).status_code == 401
    assert (
        await client.post("/scans", json={"url": "https://site.example"})
    ).status_code == 401


@pytest.mark.parametrize(
    "url,status",
    [
        ("https://other.example", 403),
        ("https://site.example/?q=private-marker", 422),
        ("https://site.example/path", 422),
        ("invalid", 422),
    ],
)
async def test_reject_before_network(
    client: AsyncClient, site: "Site", url: str, status: int
) -> None:
    response = await client.post("/scans", json={"url": url})
    assert response.status_code == status
    assert "private-marker" not in response.text
    assert not site.calls


async def test_budget_and_robots(client: AsyncClient, site: "Site") -> None:
    site.routes["/robots.txt"] = 503
    payload = {"url": "https://site.example"}
    assert (
        await client.post("/scans", json={**payload, "max_pages": 3})
    ).status_code == 422
    assert (await client.post("/scans", json=payload)).status_code == 502
    assert (await client.get("/scans")).json() == []


async def test_readiness(settings: Settings) -> None:
    async with connect(settings) as session:
        assert (await session.get("/health/ready")).status_code == 503
        assert (await session.get("/health/live")).status_code == 200
    with pytest.raises(ValueError, match="API_TOKEN"):
        create_app(settings.model_copy(update={"api_token": None}))


async def test_limits(client: AsyncClient) -> None:
    assert (await client.post("/scans", content="bad")).status_code == 415
    assert (await client.post("/scans", json={"url": "x" * 9000})).status_code == 413

    async def chunks() -> AsyncIterator[bytes]:
        yield b" " * 4096
        yield b" " * 4097

    response = await client.post(
        "/scans", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    client.headers.clear()
    assert (await client.post("/scans", content="not JSON")).status_code == 401


async def test_separate_budgets(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 10
    monkeypatch.setattr("agentready.core.limits.monotonic", lambda: now)
    settings.scans_per_minute = 1
    async with connect(settings) as session:
        session.headers["Authorization"] = (
            "Bearer " + settings.api_token.get_secret_value()
        )
        payload = {"url": "https://notapproved.example/"}
        assert (await session.post("/scans", json=payload)).status_code == 403
        blocked = await session.post(
            "/scans", json=payload, headers={"X-Forwarded-For": "192.0.2.1"}
        )
        assert blocked.status_code == 429 and blocked.headers["retry-after"] == "60"
        assert (await session.get("/health/live")).status_code == 200
        now += 60
        assert (await session.post("/scans", json=payload)).status_code == 403


async def test_production(settings: Settings) -> None:
    settings.environment = "production"
    settings.debug = False
    async with connect(settings) as session:
        assert (await session.get("/docs")).status_code == 404
        assert (await session.get("/openapi.json")).status_code == 404
    settings.debug = True
    with pytest.raises(ValueError, match="DEBUG"):
        create_app(settings)


async def test_background_persistence(client: AsyncClient, site: "Site") -> None:
    site.routes["/"] = (
        "<h1>Public guide to setting up an isolated development environment</h1>"
    )
    response = await client.post("/jobs", json={"url": "https://site.example"})
    assert response.status_code == 202
    path = "/jobs/" + response.json()["id"]
    async with asyncio.timeout(10):
        while (job := (await client.get(path)).json())["state"] in {
            "running",
            "saving",
        }:
            await asyncio.sleep(0.1)
    assert job["state"] == "completed"
    assert (await client.get("/scans/" + job["scan_id"])).json()["report"][
        "evaluation"
    ]["version"] == "2.2"
    assert (await client.delete(path)).status_code == 409


async def test_cancel_worker(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    event = asyncio.Event()

    async def wait(*args, **kwargs):
        await event.wait()

    monkeypatch.setattr("agentready.api.crawl", wait)
    request = {"url": "https://site.example"}
    response = await client.post("/jobs", json=request)
    path = "/jobs/" + response.json()["id"]
    assert (await client.post("/scans", json=request)).status_code == 429
    assert (await client.delete(path)).json()["state"] == "cancelled"
    assert (await client.get(path)).json()["state"] == "cancelled"
    assert (await client.get("/scans")).json() == []


async def test_capacity_preserves_history(
    settings: Settings, site: "Site", monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.scan_storage_limit = 1
    engine = storage.database(settings)
    storage.metadata.create_all(engine)
    engine.dispose()
    site.routes["/"] = "<title>Home</title>"
    calls = []
    monkeypatch.setattr(
        storage, "purge_expired", lambda engine, days: calls.append(days)
    )
    async with connect(settings) as session:
        session.headers["Authorization"] = (
            "Bearer " + settings.api_token.get_secret_value()
        )
        first = await session.post("/scans", json={"url": "https://site.example"})
        assert first.status_code == 201
        assert (
            await session.post("/scans", json={"url": "https://site.example"})
        ).status_code == 507
        assert (await session.get("/scans/" + first.json()["id"])).status_code == 200
    assert calls == []
    settings.scan_retention_purge_enabled = True
    async with connect(settings):
        assert calls == [settings.scan_retention_days]


async def test_server_controls_request_id(client: AsyncClient) -> None:
    marker = 'private-marker","level":"FAKE'
    response = await client.get("/health/live", headers={"X-Request-ID": marker})
    assert response.status_code == 200
    assert response.headers["x-request-id"] != marker
    assert len(response.headers["x-request-id"]) == 36
