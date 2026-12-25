"""Transactional scan history shared by the API and migration tooling."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Engine,
    Float,
    MetaData,
    String,
    Table,
    Uuid,
    create_engine,
    delete,
    insert,
    select,
)
from sqlalchemy.engine import make_url

from agentready.core.config import Settings

metadata = MetaData()
scans = Table(
    "scans",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("target", String(2048), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, index=True),
    Column("score", Float),
    Column("report", JSON, nullable=False),
)


def database(settings: Settings) -> Engine:
    """Construct a pool lazily so CLI-only use needs no database."""
    if settings.database_url is None:
        raise ValueError("Set DATABASE_URL before starting the service.")
    url = make_url(settings.database_url.get_secret_value())
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    if url.drivername not in ("postgresql+psycopg", "sqlite"):
        raise ValueError("Unsupported database driver.")
    options = {"connect_timeout": 5} if url.get_backend_name() == "postgresql" else {}
    return create_engine(
        url, pool_pre_ping=True, hide_parameters=True, connect_args=options
    )


def save_scan(engine: Engine, target: str, report: dict[str, Any]) -> UUID:
    """Commit one complete report. Never store query strings or raw responses."""
    key = uuid4()
    with engine.begin() as connection:
        connection.execute(
            insert(scans).values(
                id=key,
                target=target.partition("?")[0],
                created_at=datetime.now(UTC),
                score=report["site_score"],
                report=report,
            )
        )
    return key


def history(engine: Engine, limit: int, offset: int = 0) -> list[dict[str, Any]]:
    """Avoid loading full JSON documents for the history view."""
    query = (
        select(scans.c.id, scans.c.created_at, scans.c.target, scans.c.score)
        .order_by(scans.c.created_at.desc(), scans.c.id.desc())
        .limit(limit)
        .offset(offset)
    )
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(query).mappings()]


def get_scan(engine: Engine, key: UUID) -> dict[str, Any] | None:
    """Return an immutable snapshot by scan ID."""
    with engine.connect() as connection:
        row = (
            connection.execute(select(scans).where(scans.c.id == key))
            .mappings()
            .one_or_none()
        )
        return dict(row) if row else None


def ready(engine: Engine) -> None:
    """Verify the migrated schema, including its report column."""
    with engine.connect() as connection:
        connection.execute(select(scans).limit(0))


def purge_expired(engine: Engine, retention_days: int) -> int:
    """Delete scan snapshots older than retention_days and return deleted count."""
    cutoff = datetime.now(UTC) - timedelta(days=max(1, retention_days))
    with engine.begin() as connection:
        result = connection.execute(delete(scans).where(scans.c.created_at < cutoff))
        return int(result.rowcount or 0)
