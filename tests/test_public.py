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


async def test_public_ai_origin_isolation_and_validation(site: "Site") -> None:
    app = create_public_app(
        Settings(_env_file=None, public_origins=ORIGIN, gemini_api_key=None)
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as session:
        assert (
            await session.post(
                "/v1/ai/analyze",
                json={"scan_id": "x", "ai_token": "1.bad"},
                headers={"Origin": "https://evil.example"},
            )
        ).status_code == 403
        assert (
            await session.post(
                "/v1/ai/assistant",
                json={"scan_id": "x", "ai_token": "1.bad", "question": "Score?"},
                headers={"Origin": "https://evil.example"},
            )
        ).status_code == 403
        # P0-1: free-form report payload is rejected (extra="forbid")
        assert (
            await session.post(
                "/v1/ai/analyze",
                json={"scan_id": "x", "ai_token": "1.bad", "report": {}},
                headers={"Origin": ORIGIN},
            )
        ).status_code == 422
        # P0-1: invalid or missing capability token returns 403 before budget/cache
        assert (
            await session.post(
                "/v1/ai/analyze",
                json={"scan_id": "missing-id", "ai_token": "9999999999.deadbeef"},
                headers={"Origin": ORIGIN},
            )
        ).status_code == 403
        assert (
            await session.post(
                "/v1/ai/analyze",
                content="plain",
                headers={"Origin": ORIGIN, "Content-Type": "text/plain"},
            )
        ).status_code == 415
        assert (
            await session.post(
                "/v1/ai/analyze",
                content=b'{"x":"' + b"a" * 20_000 + b'"}',
                headers={"Origin": ORIGIN, "Content-Type": "application/json"},
            )
        ).status_code == 413
        # P3-5: public status exposes ONLY configured and model (no telemetry)
        status_resp = await session.get("/v1/ai/status", headers={"Origin": ORIGIN})
        assert status_resp.status_code == 200
        assert status_resp.headers["X-AgentReady-AI"] == "1"
        assert (
            "x-agentready-ai"
            in status_resp.headers["access-control-expose-headers"].lower()
        )
        assert status_resp.json() == {"configured": False, "model": None}
        # P2-4: security headers applied to JSON responses too
        assert status_resp.headers["x-content-type-options"] == "nosniff"
        assert status_resp.headers["x-frame-options"] == "DENY"
        assert status_resp.headers["referrer-policy"] == "no-referrer"
        assert "x-request-id" in status_resp.headers


@pytest.mark.parametrize("per_scan", [True, False])
async def test_public_ai_cached_crawl_and_assistant(
    site: "Site", per_scan: bool
) -> None:
    from pydantic import BaseModel, SecretStr

    from agentready.llm import GeminiClient
    from agentready.llm.client import FunctionCallPayload, TurnResult

    class FakeBackend:
        def __init__(self, script: list[TurnResult]) -> None:
            self.script = list(script)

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
            return self.script.pop(0)

    site.routes.update(
        {
            "/": (
                '<html lang="en"><head><title>Docs</title>'
                '<meta name="description" content="Install guide"></head>'
                "<body><main><h1>Docs</h1><p>Install</p>"
                "<pre>pip install demo-pkg</pre>"
                '<img src="/x.png"></main></body></html>'
            ),
        }
    )
    audit_json = json.dumps(
        {
            "summary": "Install task verified; image alt text is missing.",
            "site_purpose_assessment": "Static documentation page.",
            "readiness_verdict": "moderate",
            "readiness_rationale": "Extraction works; accessibility needs alt text.",
            "issues": [
                {
                    "severity": "high",
                    "area": "accessibility",
                    "title": "Missing alt text",
                    "evidence": "1 of 1 images missing alt",
                    "rule_or_check": "alt",
                    "affected_paths": ["/"],
                }
            ],
            "recommendations": [],
            "navigation_simulation": [],
            "task_assessments": [],
        }
    )
    assist_json = json.dumps(
        {
            "answer": "Add alt text to /x.png on /.",
            "cited_paths": ["/", "/ghost"],
            "cited_checks": ["accessibility", "fake"],
            "suggested_actions": ["Add descriptive alt text."],
        }
    )
    cfg = Settings(
        _env_file=None,
        public_origins=ORIGIN,
        gemini_enabled=True,
        gemini_api_key=SecretStr("AIzaSyFakeUnitTestKeyDoNotExpose00000"),
        scans_per_minute=6 if per_scan else 2,
        gemini_per_scan_limit=2 if per_scan else 3,
        gemini_requests_per_minute=30,
    )
    backend = FakeBackend(
        [
            TurnResult(
                function_calls=[
                    FunctionCallPayload(
                        name="run_retrieval_task", args={"task": "install"}
                    )
                ],
                prompt_tokens=60,
                output_tokens=20,
            ),
            TurnResult(text="Tool complete", prompt_tokens=70, output_tokens=10),
            TurnResult(text=audit_json, prompt_tokens=120, output_tokens=100),
            TurnResult(
                function_calls=[
                    FunctionCallPayload(name="list_evaluation_checks", args={})
                ],
                prompt_tokens=50,
                output_tokens=10,
            ),
            TurnResult(text="Done", prompt_tokens=60, output_tokens=10),
            TurnResult(text=assist_json, prompt_tokens=80, output_tokens=50),
        ]
    )
    app = create_public_app(cfg, gemini_client=GeminiClient(cfg, backend=backend))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://test",
        headers={"Origin": ORIGIN},
    ) as session:
        scan_resp = await session.post("/v1/analyze", json=TARGET)
        scan = json.loads(scan_resp.text.splitlines()[-1])["scan"]
        ai_token = scan["ai_token"]
        assert ai_token and "." in ai_token

        # P0-1: tampered token fails with 403 and does NOT consume AI budget
        tampered = await session.post(
            "/v1/ai/analyze", json={"scan_id": scan["id"], "ai_token": ai_token + "x"}
        )
        assert tampered.status_code == 403

        for key, value in (
            ("scan_id", "another"),
            ("ai_token", "1.analyze.dead"),
            ("ai_token", ai_token + "\u00e9"),
        ):
            data = {"scan_id": scan["id"], "ai_token": ai_token}
            data[key] = value
            assert (await session.post("/v1/ai/analyze", json=data)).status_code == 403
        # P3-5: configured public status still exposes zero telemetry
        st = await session.get("/v1/ai/status")
        assert set(st.json().keys()) == {"configured", "model"}
        assert st.json()["configured"] is True

        ai_resp = await session.post(
            "/v1/ai/analyze", json={"scan_id": scan["id"], "ai_token": ai_token}
        )
        assert ai_resp.status_code == 200
        ai_data = ai_resp.json()
        assert "usage" not in ai_data
        assert ai_data["provider"] == "gemini"
        assert ai_data["deterministic_score"] == scan["score"]
        assert ai_data["tool_trace"][0]["tool"] == "run_retrieval_task"
        assert "AIzaSyFakeUnitTestKey" not in ai_resp.text

        assist_resp = await session.post(
            "/v1/ai/assistant",
            json={
                "scan_id": scan["id"],
                "ai_token": ai_token,
                "question": "What should I fix?",
            },
        )
        assert assist_resp.status_code == 200
        assist_data = assist_resp.json()
        assert "usage" not in assist_data
        assert assist_data["provider"] == "gemini"
        assert assist_data["cited_paths"] == ["/"]
        assert assist_data["cited_checks"] == ["accessibility"]
        assert assist_data["rejected_citations"] == 2

        # A lifetime allowance cannot be renewed by waiting on the same scan.
        limited = await session.post(
            "/v1/ai/analyze", json={"scan_id": scan["id"], "ai_token": ai_token}
        )
        assert limited.status_code == 429
        if per_scan:
            assert "Scan allowance" in limited.json()["detail"]
        else:
            assert "retry-after" in limited.headers


async def test_public_turnstile_verification(site: "Site") -> None:
    site.routes["/"] = "<h1>Verified</h1>"
    seen: list[str] = []

    async def verify_token(token: str) -> bool:
        seen.append(token)
        return token == "good-token"

    app = create_public_app(
        Settings(_env_file=None, public_origins=ORIGIN, gemini_api_key=None),
        turnstile_verifier=verify_token,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://test",
        headers={"Origin": ORIGIN},
    ) as session:
        assert (await session.post("/v1/analyze", json=TARGET)).status_code == 403
        assert (
            await session.post(
                "/v1/analyze", json={**TARGET, "turnstile_token": "bad-token"}
            )
        ).status_code == 403
        ok = await session.post(
            "/v1/analyze", json={**TARGET, "turnstile_token": "good-token"}
        )
        assert ok.status_code == 200
        assert seen == ["bad-token", "good-token"]


async def test_production_gate(site: "Site") -> None:
    site.routes["/"] = "<h1>Guide</h1>"
    app = create_public_app(
        Settings(
            environment="production",
            public_origins=ORIGIN,
            gemini_enabled=True,
            database_url=None,
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://test",
        headers={"Origin": ORIGIN},
    ) as session:
        assert not (await session.get("/v1/ai/status")).json()["configured"]
        scan = json.loads(
            (await session.post("/v1/analyze", json=TARGET)).text.splitlines()[-1]
        )["scan"]
        assert "ai_token" not in scan
        for op in ("analyze", "assistant", "fixes"):
            data = {"scan_id": scan["id"]}
            if op == "assistant":
                data["question"] = "Why?"
            assert (await session.post("/v1/ai/" + op, json=data)).status_code == 422


@pytest.mark.parametrize(
    "host,action,expected",
    [
        ("app.example", "agentready_scan", True),
        ("other.example", "agentready_scan", False),
        ("app.example", "other", False),
        ("app.example", None, False),
    ],
)
async def test_turnstile_origin_and_action(monkeypatch, host, action, expected):
    from agentready.public import _verify_turnstile_remote

    async def post(self, url, **kwargs):
        assert url == "https://challenges.cloudflare.com/turnstile/v0/siteverify"
        return httpx.Response(
            200, json={"success": True, "hostname": host, "action": action}
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert (
        await _verify_turnstile_remote("fixture", "response", "app.example") is expected
    )


async def test_server_controls_request_id(client: httpx.AsyncClient) -> None:
    marker = 'private-marker","level":"FAKE'
    response = await client.get("/health/live", headers={"X-Request-ID": marker})
    assert response.status_code == 200
    assert response.headers["x-request-id"] != marker
    assert len(response.headers["x-request-id"]) == 36
