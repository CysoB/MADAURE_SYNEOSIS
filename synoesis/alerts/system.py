"""Alerts about Synoesis itself: a connector down, a quota spent, a full disk, a failed backup,
a source that left probation. Same list and same channel as the others; no question, no note
and no content ever goes into them, only the name of what needs attention."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.alerts.ntfy import send
from synoesis.core.config import Settings
from synoesis.core.models import Alert

Severity = Literal["info", "warning", "critical"]
COOLDOWN = timedelta(hours=12)


def raise_alert(
    session: Session, settings: Settings, rule: str, title: str, body: str = "",
    severity: Severity = "warning", key: str = "", page: str = "health",
    payload: dict[str, Any] | None = None,
) -> Alert | None:  # fmt: skip
    """One alert per subject and half-day; the others only add to its count."""
    now, dedup = datetime.now(UTC), f"system:{rule}:{key}"
    previous = session.scalar(
        select(Alert).where(Alert.dedup_key == dedup).order_by(Alert.created_at.desc()).limit(1)
    )
    if previous is not None and previous.created_at > now - COOLDOWN:
        previous.occurrences += 1
        return None
    alert = Alert(
        rule=f"system.{rule}", severity=severity, dedup_key=dedup, group_key=f"system:{rule}",
        title=title, body=body, payload=payload or {}, status="new",
    )  # fmt: skip
    session.add(alert)
    session.flush()
    if severity != "info":
        click = f"{settings.app_public_url.rstrip('/')}/{page}"
        if send(settings, f"SYNOESIS : {title}", body, severity, click):
            alert.notified_at = now
    return alert
