"""How the requests of the day are split between the uses, as the user set it.

A share is a guarantee, not a ceiling: a use goes over its own as long as what is left covers
what the others may still claim. A use that is switched off claims nothing. The analyst is never
stopped here: only the real quota of the provider can do that."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from synoesis.core.models import LLMUsage
from synoesis.flow.settings import FlowSettings, current
from synoesis.llm.quota import INTERACTIVE, ModelState, llm_priority

USES = {
    "claims": "claims", "classify": "claims", "entities": "claims",
    "translate": "titles", "label": "titles", "narrative": "titles",
    "eval": "benches", "gate": "benches",
}  # fmt: skip
# Set by the benches: they call the same flows as an analyst.
bench: ContextVar[bool] = ContextVar("llm_bench", default=False)
RETRY = timedelta(minutes=30)


def use_of(purpose: str) -> str:
    return "benches" if bench.get() else USES.get(purpose.split(".")[0], "investigations")


def claimed(flow: FlowSettings) -> dict[str, int]:
    """Share of each use that runs now."""
    shares = dict(flow.llm_shares)
    if not flow.analyse or flow.steps["llm"] != "on":
        shares["claims"] = 0
    if not flow.analyse or flow.steps["translate"] != "on":
        shares["titles"] = 0
    return shares


def spent(
    use: str, used: Mapping[str, int], left: int, limit: int, shares: Mapping[str, int]
) -> bool:
    """Must this use wait? `left` and `limit` are requests of the models it may call."""
    total = sum(shares.values()) or 1
    mine = limit * shares.get(use, 0) / total
    if used.get(use, 0) < mine:
        return False
    others = sum(
        max(0.0, limit * share / total - used.get(name, 0))
        for name, share in shares.items()
        if name != use and name != "benches"
    )
    return left <= others


_used: dict[tuple[str, ...], tuple[float, dict[str, int]]] = {}


def _count(models: tuple[str, ...]) -> dict[str, int]:
    """Requests of the last 24 hours by use. Benches are told apart by their purpose only."""
    from synoesis.core.db import session_scope

    at, found = _used.get(models, (-1e9, {}))
    if time.monotonic() - at > 60:
        since = datetime.now(UTC) - timedelta(hours=24)
        query = (
            select(LLMUsage.purpose, func.count())
            .where(LLMUsage.at >= since, LLMUsage.status != "rate_limited")
            .where(LLMUsage.model.in_(models))
            .group_by(LLMUsage.purpose)
        )
        found = {}
        with session_scope(readonly=True) as session:
            for purpose, count in session.execute(query):
                use = USES.get(str(purpose).split(".")[0], "investigations")
                found[use] = found.get(use, 0) + count
        _used[models] = (time.monotonic(), found)
    return found


def daily_share() -> Callable[[str, list[ModelState]], datetime | None]:
    def check(purpose: str, states: list[ModelState]) -> datetime | None:
        use = use_of(purpose)
        if use == "investigations" and llm_priority.get() == INTERACTIVE:
            return None
        now = datetime.now(UTC)
        known = [s for s in states if s.available and s.limit_requests]
        if not known:
            return None
        limit = sum(s.limit_requests or 0 for s in known)
        left = sum(s.requests_left(now) or 0 for s in known)
        used = _count(tuple(sorted(s.model for s in known)))
        return now + RETRY if spent(use, used, left, limit, claimed(current())) else None

    return check
