"""Transactional scan history shared by the API and migration tooling."""

from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Engine,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Uuid,
    and_,
    create_engine,
    delete,
    func,
    insert,
    select,
    update,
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
daily_llm_usage = Table(
    "daily_llm_usage",
    metadata,
    Column("day", String(10), primary_key=True),
    Column("tokens", Integer, nullable=False, default=0),
)
llm_usage_ledger = Table(
    "llm_usage_ledger",
    metadata,
    Column("day", String(10), primary_key=True),
    Column("route", String(64), primary_key=True),
    Column("requests", Integer, nullable=False, default=0),
    Column("prompt_tokens", Integer, nullable=False, default=0),
    Column("output_tokens", Integer, nullable=False, default=0),
    Column("total_tokens", Integer, nullable=False, default=0),
    Column("estimated_cost_usd", Float, nullable=False, default=0.0),
)
shared_reports = Table(
    "shared_reports",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("target", String(2048), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False, index=True),
    Column("score", Float),
    Column("snapshot", JSON, nullable=False),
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


class StorageFull(Exception):
    """Snapshot capacity reached without evicting earlier evidence."""


def save_scan(
    engine: Engine, target: str, report: dict[str, Any], *, limit: int = 1000
) -> UUID:
    """Commit one complete report. Never store query strings or raw responses."""
    key = uuid4()
    with engine.begin() as connection:
        # Serialize the count and insert even across independent API processes.
        if engine.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            connection.exec_driver_sql("LOCK TABLE scans IN SHARE ROW EXCLUSIVE MODE")
        if (
            connection.execute(select(func.count()).select_from(scans)).scalar_one()
            >= limit
        ):
            raise StorageFull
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


def record_llm_usage(
    engine: Engine,
    route: str,
    *,
    requests: int = 0,
    prompt_tokens: int = 0,
    output_tokens: int = 0,
    total_tokens: int = 0,
    estimated_cost_usd: float = 0.0,
) -> None:
    """Persist daily per-route LLM token and cost metrics [F7]."""
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    route_key = route[:64]
    with engine.begin() as connection:
        existing = (
            connection.execute(
                select(llm_usage_ledger).where(
                    and_(
                        llm_usage_ledger.c.day == day,
                        llm_usage_ledger.c.route == route_key,
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        if existing is None:
            connection.execute(
                insert(llm_usage_ledger).values(
                    day=day,
                    route=route_key,
                    requests=max(0, requests),
                    prompt_tokens=max(0, prompt_tokens),
                    output_tokens=max(0, output_tokens),
                    total_tokens=max(0, total_tokens),
                    estimated_cost_usd=round(max(0.0, estimated_cost_usd), 8),
                )
            )
            return
        connection.execute(
            update(llm_usage_ledger)
            .where(
                and_(
                    llm_usage_ledger.c.day == day,
                    llm_usage_ledger.c.route == route_key,
                )
            )
            .values(
                requests=int(existing["requests"]) + max(0, requests),
                prompt_tokens=int(existing["prompt_tokens"]) + max(0, prompt_tokens),
                output_tokens=int(existing["output_tokens"]) + max(0, output_tokens),
                total_tokens=int(existing["total_tokens"]) + max(0, total_tokens),
                estimated_cost_usd=round(
                    float(existing["estimated_cost_usd"])
                    + max(0.0, estimated_cost_usd),
                    8,
                ),
            )
        )


def daily_llm_summary(engine: Engine, days: int = 30) -> list[dict[str, Any]]:
    """Return recent daily per-route LLM usage records newest first [F7]."""
    cutoff = (datetime.now(UTC) - timedelta(days=max(1, days))).strftime("%Y-%m-%d")
    query = (
        select(llm_usage_ledger)
        .where(llm_usage_ledger.c.day >= cutoff)
        .order_by(llm_usage_ledger.c.day.desc(), llm_usage_ledger.c.route.asc())
    )
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(query).mappings()]


def save_shared_report(
    engine: Engine,
    target: str,
    snapshot: dict[str, Any],
    *,
    ttl_days: int = 30,
) -> str:
    """Persist a sanitized report snapshot under an unguessable ID [F5]."""
    share_id = token_urlsafe(18)
    now = datetime.now(UTC)
    expires = now + timedelta(days=max(1, ttl_days))
    with engine.begin() as connection:
        connection.execute(
            insert(shared_reports).values(
                id=share_id,
                target=target.partition("?")[0][:2048],
                created_at=now,
                expires_at=expires,
                score=snapshot.get("score"),
                snapshot=snapshot,
            )
        )
    return share_id


def get_shared_report(engine: Engine, share_id: str) -> dict[str, Any] | None:
    """Return an unexpired shared report snapshot by ID [F5]."""
    now = datetime.now(UTC)
    with engine.connect() as connection:
        row = (
            connection.execute(
                select(shared_reports).where(shared_reports.c.id == share_id)
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        expires = row["expires_at"]
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if expires <= now:
            return None
        return dict(row)


def purge_expired_shares(engine: Engine) -> int:
    """Delete expired shared report permalinks [F5]."""
    now = datetime.now(UTC)
    with engine.begin() as connection:
        result = connection.execute(
            delete(shared_reports).where(shared_reports.c.expires_at <= now)
        )
        return int(result.rowcount or 0)
