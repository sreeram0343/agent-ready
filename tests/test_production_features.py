"""Tests for F2 (PR gate), F4 (grounded fixes), F5 (permalinks), F6 (protocols) and F7 (usage ledger)."""

import json
import sys
from pathlib import Path
from secrets import token_hex

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from agentready import storage
from agentready.analyzer.crawler import CrawlReport
from agentready.analyzer.fetcher import Fetcher
from agentready.analyzer.parser import parse_html
from agentready.analyzer.protocols import verify_protocols
from agentready.api import create_app, summarize
from agentready.core.config import Settings
from agentready.llm import GeminiClient, generate_fixes
from agentready.llm.client import TurnResult
from agentready.public import create_public_app

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from compare_reports import compare_reports  # noqa: E402

pytestmark = pytest.mark.anyio
ORIGIN = "https://app.example"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_f6_protocol_verification(monkeypatch: pytest.MonkeyPatch) -> None:
    routes = {
        "/openapi.json": httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={
                "openapi": "3.1.0",
                "info": {"title": "API"},
                "paths": {"/items": {}},
            },
        ),
        "/.well-known/ai-plugin.json": httpx.Response(404),
        "/.well-known/mcp.json": httpx.Response(
            200,
            headers={"content-type": "application/json"},
            text="not-json",
        ),
    }

    async def handle(req: httpx.Request) -> httpx.Response:
        return routes.get(req.url.path, httpx.Response(404))

    monkeypatch.setattr(
        "agentready.analyzer.fetcher.PublicTransport",
        lambda: httpx.MockTransport(handle),
    )
    page = parse_html(
        b"<html><body><h1>Home</h1></body></html>", "https://site.example/"
    )
    async with Fetcher(Settings(_env_file=None)) as fetcher:
        checks = await verify_protocols("https://site.example/", [page], fetcher)
    by_kind = {c.kind: c for c in checks}
    assert by_kind["openapi"].reachable and by_kind["openapi"].valid_schema
    assert not by_kind["ai_plugin"].reachable
    assert by_kind["mcp"].reachable and not by_kind["mcp"].valid_schema


async def test_f4_grounded_fixes_generator() -> None:
    home = parse_html(
        b"<html><body><main><h1>Docs</h1></main></body></html>",
        "https://atlas.example/",
    )
    report = summarize(CrawlReport(pages=[home], attempted=1))

    # Fallback mode works without Gemini credentials
    unconfigured = GeminiClient(Settings(_env_file=None, gemini_api_key=None))
    fb = await generate_fixes(report, unconfigured, target="https://atlas.example/")
    assert fb.provider == "fallback"
    assert "# atlas.example" in fb.llms_txt
    assert fb.meta_snippets and "title" in fb.meta_snippets[0].missing_rules

    # Gemini mode strips hallucinated paths
    class FakeBackend:
        async def generate(
            self,
            *,
            model: str,
            contents: object,
            system_instruction: str,
            temperature: float,
            max_output_tokens: int,
            response_schema: type[BaseModel] | None = None,
            tools: object = None,
        ) -> TurnResult:
            return TurnResult(
                text=json.dumps(
                    {
                        "site_name": "Atlas",
                        "site_summary": "Developer docs for Atlas CLI.",
                        "page_descriptions": {
                            "/": "Main documentation landing page.",
                            "/invented": "Should be rejected.",
                        },
                    }
                ),
                prompt_tokens=80,
                output_tokens=40,
            )

    cfg = Settings(
        _env_file=None,
        gemini_enabled=True,
        gemini_api_key=SecretStr("AIzaSyFakeKeyForTestsOnly000000000"),
    )
    res = await generate_fixes(
        report,
        GeminiClient(cfg, backend=FakeBackend()),
        target="https://atlas.example/",
    )
    assert res.provider == "gemini"
    assert res.rejected_paths == ["/invented"]
    assert "/invented" not in res.llms_txt
    assert res.jsonld["name"] == "Atlas"


async def test_f5_shareable_permalinks_public_and_sql(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html lang=en><title>T</title><h1>H</h1></html>",
        )

    monkeypatch.setattr(
        "agentready.analyzer.fetcher.PublicTransport",
        lambda: httpx.MockTransport(handle),
    )
    app = create_public_app(
        Settings(_env_file=None, public_origins=ORIGIN, gemini_api_key=None)
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://test",
        headers={"Origin": ORIGIN},
    ) as session:
        scan_resp = await session.post(
            "/v1/analyze", json={"url": "https://site.example/"}
        )
        scan = json.loads(scan_resp.text.splitlines()[-1])["scan"]
        # Bad capability token denied
        assert (
            await session.post(
                "/v1/reports", json={"scan_id": scan["id"], "ai_token": "1.bad"}
            )
        ).status_code == 403
        created = await session.post(
            "/v1/reports", json={"scan_id": scan["id"], "ai_token": scan["ai_token"]}
        )
        assert created.status_code == 201
        share_id = created.json()["id"]
        fetched = await session.get(f"/v1/reports/{share_id}")
        assert fetched.status_code == 200
        assert fetched.json()["target"] == "https://site.example/"
        assert (await session.get("/v1/reports/missing")).status_code == 404

    engine = storage.database(
        Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 's.db'}")
    )
    try:
        storage.metadata.create_all(engine)
        sid = storage.save_shared_report(
            engine, "https://site.example/?q=x", {"score": 80}
        )
        row = storage.get_shared_report(engine, sid)
        assert row is not None and row["target"] == "https://site.example/"
        assert storage.purge_expired_shares(engine) == 0
    finally:
        engine.dispose()


async def test_f7_usage_ledger_and_api_endpoint(tmp_path: Path) -> None:
    token = token_hex(32)
    cfg = Settings(
        _env_file=None,
        database_url=SecretStr(f"sqlite:///{tmp_path / 'u.db'}"),
        api_token=SecretStr(token),
        approved_origins="https://atlas.example",
        gemini_api_key=None,
    )
    engine = storage.database(cfg)
    storage.metadata.create_all(engine)
    storage.record_llm_usage(
        engine,
        "analyze",
        requests=1,
        prompt_tokens=100,
        output_tokens=50,
        total_tokens=150,
        estimated_cost_usd=0.001,
    )
    storage.record_llm_usage(
        engine,
        "analyze",
        requests=1,
        prompt_tokens=200,
        output_tokens=100,
        total_tokens=300,
        estimated_cost_usd=0.002,
    )
    summary = storage.daily_llm_summary(engine, days=7)
    assert len(summary) == 1
    assert summary[0]["requests"] == 2
    assert summary[0]["total_tokens"] == 450
    engine.dispose()

    app = create_app(cfg)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client,
    ):
        assert (await client.get("/ai/usage")).status_code == 401
        resp = await client.get(
            "/ai/usage", headers={"Authorization": f"Bearer {token}"}
        )
        assert resp.status_code == 200
        assert resp.json()["ledger"][0]["total_tokens"] == 450


def test_f2_compare_reports_pr_gate() -> None:
    base = {
        "site_score": 80.0,
        "pages": [
            {
                "url": "https://a.example/",
                "score": {"findings": [{"rule": "main", "passed": True}]},
            }
        ],
    }
    regressed = {
        "site_score": 68.0,
        "pages": [
            {
                "url": "https://a.example/",
                "score": {"findings": [{"rule": "main", "passed": False}]},
            }
        ],
    }
    passed, md, diff = compare_reports(regressed, base, min_score=70, max_drop=5)
    assert not passed
    assert diff["delta"] == -12.0
    assert diff["new_failures"] == [{"path": "https://a.example/", "rule": "main"}]
    assert "Gate failed" in md
    ok, _, _ = compare_reports(base, base, min_score=70, max_drop=5)
    assert ok
