"""Smoke-test built images in a disposable Compose project, including rollback."""

import json
import os
import secrets
import subprocess
from pathlib import Path

import httpx


def verify() -> None:
    """Never use a developer's database, token or approved website list."""
    project = "agentready-check-" + secrets.token_hex(6)
    token = secrets.token_hex(32)
    env = dict(os.environ)
    env.update(
        API_TOKEN=token,
        POSTGRES_PASSWORD=secrets.token_hex(24),
        APPROVED_ORIGINS="",
        WEB_PORT="0",
        API_PORT="0",
        RELEASE=os.getenv("RELEASE", "local"),
    )

    def compose(*args: str, body: str | None = None) -> str:
        return subprocess.run(
            ["docker", "compose", "-p", project, *args],
            env=env,
            input=body,
            text=True,
            stdout=subprocess.PIPE,
            check=True,
        ).stdout.strip()

    try:
        compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "120")
        api = "http://" + compose("port", "api", "8000")
        web = "http://" + compose("port", "web", "3000")
        headers = {"Authorization": "Bearer " + token}
        with httpx.Client(timeout=15, trust_env=False) as client:
            assert client.get(api + "/health/live").status_code == 200
            assert client.get(api + "/health/ready").status_code == 200
            assert client.get(api + "/scans").status_code == 401
            dashboard = client.get(web)
            assert dashboard.status_code == 200
            assert dashboard.headers["x-frame-options"] == "DENY"
            assert client.get(api + "/docs").status_code == 404
            large = client.post(
                web + "/api/scans", headers=headers, json={"url": "x" * 9000}
            )
            assert large.status_code == 413
            assert client.get(web + "/api/scans", headers=headers).json() == []
            assert (
                client.post(
                    web + "/api/scans",
                    headers=headers,
                    json={"url": "https://atlas.example"},
                ).status_code
                == 403
            )
            # Run competing writers only inside this disposable Compose project.
            # No provider key, SDK or upstream request is involved.
            compose(
                "exec",
                "-T",
                "api",
                "python",
                "-",
                body="""
from concurrent.futures import ThreadPoolExecutor
from agentready.core.config import Settings
from agentready.core.ledger import Ledger
from agentready.storage import database
cfg=Settings(gemini_enabled=True,gemini_daily_token_limit=100,gemini_max_concurrent_requests=4)
db=database(cfg)
assert db.dialect.name=="postgresql"
ledger=Ledger(db,cfg)
assert ledger.reserve(60) is None
ledger.switch(True)
with ThreadPoolExecutor(8) as pool:
    keys=list(filter(None,pool.map(ledger.reserve,[60]*8)))
assert len(keys)==1
ledger.finish(keys[0],30)
db.dispose()
""",
            )
            assert client.post(api + "/ai/pause", json={}).status_code == 401
            assert client.post(api + "/ai/pause", headers=headers, json={}).json() == {
                "paused": True
            }
            compose(
                "exec",
                "-T",
                "api",
                "python",
                "-",
                body="""
from agentready.core.config import Settings
from agentready.core.ledger import Ledger
from agentready.storage import database
cfg=Settings(gemini_enabled=True)
ledger=Ledger(database(cfg),cfg)
assert ledger.today()==30 and ledger.reserve(1) is None
""",
            )
            # Exercise the real database without contacting a third-party website.
            example = json.loads(Path("web/app/demo.json").read_text(encoding="utf-8"))[
                0
            ]
            key = compose(
                "exec",
                "-T",
                "api",
                "python",
                "-c",
                "import sys,json;from agentready.storage import Settings,database,save_scan;"
                "print(save_scan(database(Settings()),'https://atlas.example/',json.load(sys.stdin)))",
                body=json.dumps(example["report"]),
            )
            assert (
                client.get(web + "/api/scans?id=" + key, headers=headers).json()[
                    "score"
                ]
                == example["score"]
            )
            print("Health, proxy, authentication and persisted report passed")
            # Rotate the credential, then roll back the service configuration.
            for value, status in [(secrets.token_hex(32), 401), (token, 200)]:
                env["API_TOKEN"] = value
                compose("up", "-d", "--no-build", "--no-deps", "--wait", "api")
                api = "http://" + compose("port", "api", "8000")
                result = client.get(api + "/scans/" + key, headers=headers)
                assert result.status_code == status
            assert result.json()["id"] == key
            logs = compose("logs", "api")
            # Parse structured JSON log entries emitted by core.logger._JsonFormatter.
            seen_scan_detail = False
            for line in logs.splitlines():
                start = line.find("{")
                if start < 0:
                    continue
                try:
                    record = json.loads(line[start:])
                except ValueError:
                    continue
                if (
                    isinstance(record, dict)
                    and record.get("route") == "/scans/{key}"
                    and record.get("status") == 200
                ):
                    seen_scan_detail = True
                    break
            assert seen_scan_detail, "Expected structured JSON log for GET /scans/{key}"
            assert token not in logs
            print("Configuration rollback, data retention and request logs passed")
    finally:
        # Only the random project and its newly created volume are removed.
        compose("down", "--volumes")


if __name__ == "__main__":
    verify()
