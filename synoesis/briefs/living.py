"""Living brief of a watchlist: a new version each time its events change.

Same rules as the brief of the day: code picks the facts, the light model words them, every
sentence is cited and verified. Versions are kept; none is overwritten.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.alerts.engine import matches_watchlist
from synoesis.briefs.daily import BriefFact, select_facts, write_facts
from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.geo import centroid
from synoesis.core.models import Event, Watchlist, WatchlistBrief
from synoesis.llm.provider import LLMProvider, ProviderUnavailable
from synoesis.llm.queue import BRIEF, QueuedTask, enqueue_tasks

log = logging.getLogger(__name__)


class LivingBrief(BaseModel):
    watchlist_id: str
    version: int
    generated_at: datetime
    window_from: datetime
    window_to: datetime
    model: str | None = None
    facts: list[BriefFact] = []
    added: list[str] = []  # titles of the events that entered since the previous version
    dropped: list[str] = []
    removed: int = 0
    note: str | None = None


def watched_events(session: Session, watchlist: Watchlist, since: datetime) -> list[Event]:
    rows = session.scalars(
        select(Event).where(func.coalesce(Event.last_reported_at, Event.created_at) >= since)
    )
    out = []
    for event in rows:
        point = centroid(event.country_code) if event.country_code else None
        if matches_watchlist(
            watchlist,
            country=event.country_code,
            category=event.category,
            title=event.title,
            lon=point[1] if point else None,
            lat=point[0] if point else None,
            entity_ids=[str(i) for i in event.entity_ids or []],
            confidence=event.confidence,
        ):
            out.append(event)
    return out


def signature(events: list[Event]) -> str:
    """Changes when an event enters, leaves, or gains sources, status or contradictions."""
    state = sorted(
        [
            str(e.id),
            e.category,
            e.confirmation_level,
            e.publishers_count or 0,
            e.contradiction_count or 0,
        ]
        for e in events
    )
    return hashlib.sha256(json.dumps(state).encode()).hexdigest()


def newest(session: Session, watchlist_id: uuid.UUID) -> WatchlistBrief | None:
    return session.scalar(
        select(WatchlistBrief)
        .where(WatchlistBrief.watchlist_id == watchlist_id)
        .order_by(WatchlistBrief.version.desc())
        .limit(1)
    )


def enqueue_changed(session: Session, settings: Settings, now: datetime | None = None) -> int:
    """Queue the watchlists whose events moved, once the debounce delay has passed."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=settings.living_brief_days)
    changed = []
    for watchlist in session.scalars(select(Watchlist).where(Watchlist.enabled.is_(True))):
        last = newest(session, watchlist.id)
        if last and now - last.generated_at < timedelta(seconds=settings.living_brief_debounce_s):
            continue
        events = watched_events(session, watchlist, since)
        if (not events and last is None) or (last and last.signature == signature(events)):
            continue
        changed.append(str(watchlist.id))
    return enqueue_tasks(session, "brief.watchlist", changed, BRIEF)


def build_version(
    settings: Settings, provider: LLMProvider | None, verifier: Any, watchlist_id: uuid.UUID
) -> LivingBrief | None:
    until = datetime.now(UTC)
    since = until - timedelta(days=settings.living_brief_days)
    with session_scope(readonly=True) as session:
        watchlist = session.get(Watchlist, watchlist_id)
        if watchlist is None:
            return None
        events = watched_events(session, watchlist, since)
        mark = signature(events)
        previous = newest(session, watchlist_id)
        if previous is not None and previous.signature == mark and previous.model:
            return None  # nothing moved since the last worded version
        candidates = select_facts(session, since, until, settings.living_brief_max_facts, events)
        facts, removed, model = write_facts(candidates, provider, verifier)
        before = {
            f["event_id"]: f["title"] for f in (previous.payload["facts"] if previous else [])
        }
        now_ids = {f.event_id: f.title for f in facts}
        brief = LivingBrief(
            watchlist_id=str(watchlist_id),
            version=(previous.version if previous else 0) + 1,
            generated_at=until,
            window_from=since,
            window_to=until,
            model=model,
            facts=facts,
            added=[t for i, t in now_ids.items() if i not in before] if previous else [],
            dropped=[t for i, t in before.items() if i not in now_ids],
            removed=removed,
            note=None if facts else "Aucun événement vérifiable sur la période.",
        )
    with session_scope() as session:
        session.add(
            WatchlistBrief(
                watchlist_id=watchlist_id,
                version=brief.version,
                signature=mark,
                payload=brief.model_dump(mode="json"),
                model=model,
                generated_at=until,
            )
        )
    return brief


class _Strict:
    """Remembers a refused call: the first version may quote the sources, but the task then
    stays open until the model has worded it."""

    def __init__(self, provider: LLMProvider) -> None:
        self.provider = provider
        self.refused: ProviderUnavailable | None = None

    def generate(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return self.provider.generate(*args, **kwargs)
        except ProviderUnavailable as exc:
            self.refused = exc
            raise


def living_brief_handler(
    settings: Settings, provider: LLMProvider
) -> Callable[[Sequence[QueuedTask]], list[int]]:
    def handle(tasks: Sequence[QueuedTask]) -> list[int]:
        from synoesis.api.deps import light_verifier

        for task in tasks:
            watchlist_id = uuid.UUID(task.ref)
            with session_scope(readonly=True) as session:
                first = newest(session, watchlist_id) is None
            if not first and (wait := _pause(provider)) is not None:
                raise wait
            strict = _Strict(provider)
            build_version(settings, strict, light_verifier(), watchlist_id)  # type: ignore[arg-type]
            if strict.refused is not None:
                raise strict.refused
        return [t.id for t in tasks]

    return handle


def _pause(provider: LLMProvider) -> ProviderUnavailable | None:
    """Known pause of every model of the route: no new version is written meanwhile."""
    probes = [p for p in getattr(provider, "providers", []) if hasattr(p, "_pick")]
    if not probes:
        return None
    last = None
    for probe in probes:
        try:
            probe._pick("brief.watchlist", "light")
            return None
        except ProviderUnavailable as exc:
            last = exc
    return last
