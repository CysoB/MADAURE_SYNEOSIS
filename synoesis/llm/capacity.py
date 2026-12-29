"""Can an investigation start now? Compares what it is expected to need with what the models
of its routes can still take, and says when enough will have been earned back."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from synoesis.core.config import Settings
from synoesis.llm.quota import DAY_S, ModelState, QuotaBook, SqlStateStore


@dataclass(frozen=True)
class Need:
    models: tuple[str, ...]
    calls: int


def wait_for(states: Sequence[ModelState], calls: int, now: datetime) -> datetime | None:
    """None when `calls` requests can leave now over these models, else the estimated time.
    A model never observed has an unknown quota: it is tried rather than waited for."""
    usable = [s for s in states if s.available]
    if not usable:
        return now + timedelta(hours=6)
    moments = [now, *(s.paused_until for s in usable if s.paused_until and s.paused_until > now)]
    rate = 0.0
    best: datetime | None = None
    for moment in sorted(set(moments)):
        ready = [s for s in usable if not (s.paused_until and s.paused_until > moment)]
        left = [s.requests_left(moment) for s in ready]
        if any(n is None for n in left):
            return None if moment == now else moment
        total = sum(n or 0 for n in left)
        if total >= calls:
            return None if moment == now else moment
        rate = sum((s.limit_requests or 0) / DAY_S for s in ready)
        if rate:
            estimate = moment + timedelta(seconds=(calls - total) / rate)
            best = min(best or estimate, estimate)
    return best or now + timedelta(hours=1)


def needs(settings: Settings) -> list[Need]:
    routes = settings.routes()
    return [
        Need(tuple(routes["t2"]), settings.t2_expected_light_calls),
        Need(tuple(routes["t2.reporter"]), settings.t2_expected_heavy_calls),
    ]


def answer_wait(settings: Settings, book: QuotaBook | None = None) -> datetime | None:
    """When a quick answer can be written again; None: now."""
    if settings.llm_provider != "groq":
        return None
    book = book or QuotaBook("groq", SqlStateStore())
    return wait_for([book.state(m) for m in settings.routes()["qa"]], 2, datetime.now(UTC))


def investigation_wait(
    settings: Settings, book: QuotaBook | None = None, share: float = 1.0
) -> datetime | None:
    """`share`: part of the investigation still to be done (a resumed one needs less)."""
    if settings.llm_provider != "groq":
        return None  # a local model has no daily quota
    book = book or QuotaBook("groq", SqlStateStore())
    now = datetime.now(UTC)
    waits = [
        wait_for([book.state(m) for m in need.models], max(1, round(need.calls * share)), now)
        for need in needs(settings)
    ]
    known = [w for w in waits if w is not None]
    return max(known) if known else None
