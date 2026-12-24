"""Per-source quota, shared by every process through PostgreSQL.

The window and its size come from the registry sheet. The connector stops cleanly before
the limit: what was already collected is kept and the source is not marked as failing."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from synoesis.core.db import session_scope
from synoesis.core.models import SourceQuotaUsage

PERIODS = {
    "10min": timedelta(minutes=10),
    "hour": timedelta(hours=1),
    "day": timedelta(days=1),
    "month": timedelta(days=30),
}


class QuotaExceeded(RuntimeError):
    """Raised BEFORE the request that would exceed the quota."""


def window_start(period: str, now: datetime) -> datetime:
    size = PERIODS[period].total_seconds()
    return datetime.fromtimestamp(now.timestamp() // size * size, tz=UTC)


class UsageStore(Protocol):
    def add(self, source_id: str, window: datetime, amount: int, limit: int) -> int | None:
        """Total used after the addition, or None when it would pass the limit."""
        ...


class SqlUsageStore:
    def add(self, source_id: str, window: datetime, amount: int, limit: int) -> int | None:
        if amount > limit:
            return None
        row = insert(SourceQuotaUsage).values(source_id=source_id, window_start=window, used=amount)
        statement = row.on_conflict_do_update(
            index_elements=["source_id", "window_start"],
            set_={"used": SourceQuotaUsage.used + amount},
            where=SourceQuotaUsage.used + amount <= limit,
        ).returning(SourceQuotaUsage.used)
        # Its own short transaction: usage counts even if the run is rolled back.
        with session_scope() as session:
            return session.scalar(statement)


class MemoryUsageStore:
    def __init__(self) -> None:
        self.used: dict[tuple[str, datetime], int] = {}

    def add(self, source_id: str, window: datetime, amount: int, limit: int) -> int | None:
        total = self.used.get((source_id, window), 0) + amount
        if total > limit:
            return None
        self.used[(source_id, window)] = total
        return total


@dataclass
class QuotaLimiter:
    source_id: str
    value: int
    period: str
    store: UsageStore
    safety: float = 0.95
    now: Callable[[], datetime] = lambda: datetime.now(UTC)

    @property
    def limit(self) -> int:
        return max(1, int(self.value * self.safety))

    def take(self, cost: int = 1) -> None:
        window = window_start(self.period, self.now())
        if self.store.add(self.source_id, window, cost, self.limit) is None:
            again = window + PERIODS[self.period]
            raise QuotaExceeded(
                f"{self.source_id}: quota {self.value}/{self.period} reached, "
                f"next window {again.isoformat()}"
            )


@dataclass(frozen=True)
class QuotaState:
    value: int
    period: str
    used: int
    remaining: int
    resets_at: datetime


def quota_states(session: object, sheets: dict[str, tuple[int, str]]) -> dict[str, QuotaState]:
    """Current window of each source (a source that made no request yet has used 0)."""
    from sqlalchemy.orm import Session

    assert isinstance(session, Session)
    now = datetime.now(UTC)
    since = now - PERIODS["month"]
    used = {
        (row.source_id, row.window_start): row.used
        for row in session.scalars(
            select(SourceQuotaUsage).where(SourceQuotaUsage.window_start >= since)
        )
    }
    out = {}
    for source_id, (value, period) in sheets.items():
        window = window_start(period, now)
        spent = used.get((source_id, window), 0)
        out[source_id] = QuotaState(
            value, period, spent, max(0, value - spent), window + PERIODS[period]
        )
    return out
