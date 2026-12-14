"""Severity of an alert, separate from confidence and urgency.

Alarmist wording is ignored. The score uses the event category, confirmation,
independent origins and contradictions already stored on the event.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

STRATEGIC = {"political_violence", "defense", "energy", "diplomacy"}
PUBLIC_SAFETY = {"protest", "cyber", "natural_disaster", "health"}


def severity_of(
    *,
    category: str | None,
    confirmation: str | None,
    origins: int,
    contradictions: int,
) -> str:
    if category not in STRATEGIC and category not in PUBLIC_SAFETY:
        # Media reach changes confidence, not the severity of a non-strategic event.
        if confirmation in {"corroborated", "widely_reported"} or origins >= 2:
            return "moderate" if not contradictions else "low"
        return "info"
    score = 0
    if category in STRATEGIC:
        score += 2
    elif category in PUBLIC_SAFETY:
        score += 1
    if confirmation == "widely_reported":
        score += 2
    elif confirmation == "corroborated":
        score += 1
    if origins >= 3:
        score += 1
    if contradictions:
        score -= 1
    if score >= 5:
        return "critical"
    if score >= 3:
        return "high"
    if score >= 2:
        return "moderate"
    if score >= 1:
        return "low"
    return "info"


def urgency_of(reported_at: datetime | None, now: datetime | None = None) -> str:
    if reported_at is None:
        return "unknown"
    now = now or datetime.now(UTC)
    if reported_at.tzinfo is None:
        reported_at = reported_at.replace(tzinfo=UTC)
    age = now - reported_at
    if age <= timedelta(hours=24):
        return "immediate"
    if age <= timedelta(days=3):
        return "recent"
    return "dated"


def confidence_of(confirmation: str | None, origins: int) -> str:
    if confirmation == "widely_reported" and origins >= 3:
        return "high"
    if confirmation in {"corroborated", "widely_reported"} or origins >= 2:
        return "medium"
    return "low"
