"""Which documents deserve a language model: those of a watchlist on a hard subject, and
those of a major event. The others keep the claims taken by rules."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.alerts.engine import matches_watchlist
from synoesis.core.models import Claim, Document, Event, Watchlist

HARD = frozenset(
    {
        "political_violence", "protest", "diplomacy", "defense", "cyber", "energy",
        "natural_disaster", "accident", "domestic_politics",
    }
)  # fmt: skip
MAJOR_ORIGINS = 3


def watchlists(session: Session) -> list[Watchlist]:
    return list(session.scalars(select(Watchlist).where(Watchlist.enabled.is_(True))))


def priority_reason(
    session: Session, document: Document, watched: Sequence[Watchlist], max_age_days: int
) -> str | None:
    moment = document.published_at or document.collected_at
    if moment and moment < datetime.now(UTC) - timedelta(days=max_age_days):
        return None
    rows = session.execute(
        select(Claim, Event).join(Event, Event.id == Claim.event_id)
        .where(Claim.document_id == document.id)
    ).all()  # fmt: skip
    for claim, event in rows:
        if (event.independent_origins or 0) >= MAJOR_ORIGINS:
            return "major_event"
        if event.category not in HARD:
            continue
        for watch in watched:
            if watch.categories and event.category not in watch.categories:
                continue
            if matches_watchlist(
                watch,
                country=claim.country_code,
                category=None,
                title=claim.quote or claim.text,
                entity_ids=[str(i) for i in claim.entity_ids or []],
            ):
                return f"watchlist:{watch.name}"
    return None
