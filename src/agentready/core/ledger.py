"""Reserve UTC quotas before each provider attempt, including retries."""

from uuid import uuid4

from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    String,
    Table,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Engine

from agentready.core.config import Settings
from agentready.core.limits import utc_day

metadata = MetaData()
control = Table(
    "ai_control",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("enabled", Integer, nullable=False),
)
attempts = Table(
    "ai_reservations",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("day", String(10), nullable=False, index=True),
    Column("tokens", Integer, nullable=False),
    Column("active", Integer, nullable=False),
)


class Ledger:
    """A single control row serializes admission across workers and connections."""

    def __init__(self, engine: Engine, settings: Settings):
        self.engine = engine
        self.cfg = settings

    def today(self) -> int:
        """Include unsettled reservations in remaining-budget calculations."""
        with self.engine.connect() as db:
            return int(
                db.scalar(
                    select(func.sum(attempts.c.tokens)).where(
                        attempts.c.day == utc_day()
                    )
                )
                or 0
            )

    def switch(self, enabled: bool) -> None:
        """Operator-only control. Never enable automatically on startup."""
        with self.engine.begin() as db:
            db.execute(
                update(control).where(control.c.id == 1).values(enabled=int(enabled))
            )

    def reserve(self, tokens: int) -> str | None:
        """A failed or abandoned call remains charged until explicitly reconciled."""
        cfg = self.cfg
        if tokens <= 0 or tokens > cfg.gemini_max_run_tokens or not cfg.gemini_enabled:
            return None
        with self.engine.begin() as db:
            # UPDATE takes a write lock even on SQLite, where FOR UPDATE is ignored.
            locked = db.execute(
                update(control)
                .where(control.c.id == 1, control.c.enabled == 1)
                .values(enabled=1)
            )
            if locked.rowcount != 1:
                return None
            today = utc_day()
            for start, requests, ceiling in (
                (today, cfg.gemini_daily_request_limit, cfg.gemini_daily_token_limit),
                (
                    today[:7] + "-01",
                    cfg.gemini_monthly_request_limit,
                    cfg.gemini_monthly_token_limit,
                ),
            ):
                count, spent = db.execute(
                    select(func.count(), func.sum(attempts.c.tokens)).where(
                        attempts.c.day >= start
                    )
                ).one()
                if count >= requests or (spent or 0) + tokens > ceiling:
                    return None
            active = db.scalar(
                select(func.count()).select_from(attempts).where(attempts.c.active == 1)
            )
            if (active or 0) >= cfg.gemini_max_concurrent_requests:
                return None
            key = uuid4().hex
            db.execute(
                insert(attempts).values(id=key, day=today, tokens=tokens, active=1)
            )
            return key

    def finish(self, key: str, used: int | None) -> None:
        """Settle once, retaining the full reservation when usage is unknown."""
        with self.engine.begin() as db:
            statement = (
                update(attempts)
                .where(attempts.c.id == key, attempts.c.active == 1)
                .values(active=0)
            )
            if used is not None and used > 0:
                statement = statement.values(tokens=used)
            db.execute(statement)
