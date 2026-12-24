"""Persist signals, detect anomalies, drop raw positions older than the retention window."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from synoesis.core.models import EpistemicStatus, Signal, SignalAnomaly


def add_signal(
    session: Session,
    *,
    source: str,
    signal_type: str,
    zone: str,
    ts: datetime,
    value: float,
    raw: bool = False,
    attributes: dict[str, object] | None = None,
    lon: float | None = None,
    lat: float | None = None,
) -> Signal:
    geom = f"SRID=4326;POINT({lon} {lat})" if lon is not None and lat is not None else None
    row = Signal(
        source=source,
        signal_type=signal_type,
        zone=zone,
        ts=ts,
        value=value,
        raw=raw,
        attributes=attributes or {},
        geom=geom,
    )
    session.add(row)
    return row


def add_anomaly(
    session: Session,
    *,
    source: str,
    signal_type: str,
    zone: str,
    ts: datetime,
    value: float,
    baseline: float | None,
    score: float,
    description: str,
    lon: float | None = None,
    lat: float | None = None,
) -> SignalAnomaly:
    geom = f"SRID=4326;POINT({lon} {lat})" if lon is not None and lat is not None else None
    row = SignalAnomaly(
        source=source,
        signal_type=signal_type,
        zone=zone,
        ts=ts,
        value=value,
        baseline=baseline,
        score=score,
        description=description,
        epistemic_status=EpistemicStatus.inference,
        geom=geom,
    )
    session.add(row)
    return row


def drop_vs_baseline(current: float, baseline: float, threshold: float = 0.4) -> float | None:
    if baseline <= 0:
        return None
    drop = (baseline - current) / baseline
    return drop if drop >= threshold else None


def purge_raw(session: Session, days: int) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=days)
    result = session.execute(delete(Signal).where(Signal.raw.is_(True), Signal.ts < cutoff))
    return int(getattr(result, "rowcount", 0) or 0)


def latest_value(session: Session, source: str, signal_type: str, zone: str) -> float | None:
    return session.scalar(
        select(Signal.value)
        .where(Signal.source == source, Signal.signal_type == signal_type, Signal.zone == zone)
        .order_by(Signal.ts.desc())
        .limit(1)
    )


def latest_ts(session: Session, source: str, signal_type: str, zone: str) -> datetime | None:
    return session.scalar(
        select(func.max(Signal.ts)).where(
            Signal.source == source, Signal.signal_type == signal_type, Signal.zone == zone
        )
    )


def moving_average(
    session: Session, source: str, signal_type: str, zone: str, days: int = 28
) -> float | None:
    since = datetime.now(UTC) - timedelta(days=days)
    return session.scalar(
        select(func.avg(Signal.value)).where(
            Signal.source == source,
            Signal.signal_type == signal_type,
            Signal.zone == zone,
            Signal.raw.is_(False),
            Signal.ts >= since,
        )
    )
