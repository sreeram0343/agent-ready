"""Verify migrations and report persistence on a disposable database."""

from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from agentready.core.config import Settings, get_settings
from agentready.storage import (
    database,
    get_scan,
    history,
    purge_expired,
    ready,
    save_scan,
)


def test_schema_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    get_settings.cache_clear()
    engine = database(get_settings())
    config = Config("alembic.ini")
    try:
        command.upgrade(config, "head")
        ready(engine)
        command.check(config)
        report = {"site_score": 73.5, "pages": [{"title": "Guide"}]}
        first = save_scan(engine, "https://site.example/?q=private-marker", report)
        second = save_scan(engine, "https://site.example/", {"site_score": None})
        assert get_scan(engine, first)["report"] == report
        assert get_scan(engine, uuid4()) is None
        assert history(engine, 1)[0]["id"] == second
        summary = history(engine, 1, 1)[0]
        assert summary["id"] == first and summary["target"] == "https://site.example/"
        assert "report" not in summary
        command.downgrade(config, "base")
        assert not inspect(engine).has_table("scans")
    finally:
        engine.dispose()
        get_settings.cache_clear()


def test_requires_database() -> None:
    with pytest.raises(ValueError, match="DATABASE_URL"):
        database(Settings(database_url=None))


def test_purge_expired(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import insert

    from agentready.storage import metadata, scans

    engine = database(
        Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'ret.db'}")
    )
    try:
        metadata.create_all(engine)
        old_id = uuid4()
        fresh_id = uuid4()
        with engine.begin() as conn:
            conn.execute(
                insert(scans),
                [
                    {
                        "id": old_id,
                        "target": "https://old.example/",
                        "created_at": datetime.now(UTC) - timedelta(days=120),
                        "score": 50.0,
                        "report": {"site_score": 50.0},
                    },
                    {
                        "id": fresh_id,
                        "target": "https://fresh.example/",
                        "created_at": datetime.now(UTC) - timedelta(days=2),
                        "score": 80.0,
                        "report": {"site_score": 80.0},
                    },
                ],
            )
        deleted = purge_expired(engine, retention_days=90)
        assert deleted == 1
        assert get_scan(engine, old_id) is None
        assert get_scan(engine, fresh_id) is not None
    finally:
        engine.dispose()
