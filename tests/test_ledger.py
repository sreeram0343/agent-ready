"""Offline quota race, restart, reconciliation and failure tests."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sqlalchemy import create_engine, insert

from agentready.core.config import Settings
from agentready.core.ledger import Ledger, control, metadata


def test_atomic_limits(tmp_path: Path, monkeypatch) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'quota.db'}")
    metadata.create_all(engine)
    with engine.begin() as db:
        db.execute(insert(control).values(id=1, enabled=0))
    cfg = Settings(
        gemini_enabled=True,
        gemini_daily_token_limit=100,
        gemini_monthly_token_limit=110,
        gemini_daily_request_limit=2,
        gemini_monthly_request_limit=3,
        gemini_max_concurrent_requests=4,
    )
    ledger = Ledger(engine, cfg)
    monkeypatch.setattr("agentready.core.ledger.utc_day", lambda: "2026-11-01")
    assert ledger.reserve(60) is None
    ledger.switch(True)
    with ThreadPoolExecutor(8) as pool:
        keys = [k for k in pool.map(ledger.reserve, [60] * 8) if k]
    assert len(keys) == 1
    ledger.finish(keys[0], 20)
    ledger.finish(keys[0], 1)
    engine.dispose()
    restarted = Ledger(engine, cfg)
    assert restarted.today() == 20
    assert restarted.reserve(81) is None
    key = restarted.reserve(70)
    assert key
    restarted.finish(key, None)
    assert restarted.reserve(1) is None
    monkeypatch.setattr("agentready.core.ledger.utc_day", lambda: "2026-11-02")
    assert restarted.reserve(21) is None
    assert restarted.reserve(10)
    assert restarted.reserve(1) is None
    monkeypatch.setattr("agentready.core.ledger.utc_day", lambda: "2026-12-01")
    restarted.switch(False)
    assert ledger.reserve(1) is None
    restarted.switch(True)
    cfg.gemini_max_concurrent_requests = 1
    assert restarted.reserve(1) is None
    engine.dispose()
