"""One day of flow against the measured quotas, without calling any model.

The clock is virtual; routes, reserves and refill are the real code (`QuotaBook`). Groq also
caps tokens per minute, so each model is held to the calls its token window can carry.
"""

from __future__ import annotations

import math
from collections import Counter, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from synoesis.core.config import Settings
from synoesis.llm.quota import MemoryStateStore, QuotaBook

STEP = timedelta(minutes=5)


@dataclass(frozen=True)
class Flow:
    """What one day brings. Defaults: averages measured on the corpus of 24 December 2026."""

    documents: int = 250
    long_share: float = 0.05  # read alone instead of in batches of eight
    skipped_share: float = 0.10  # set aside locally (sport, culture, too short)
    foreign_share: float = 0.65  # to translate
    questions: int = 25
    investigations: int = 2
    watchlist_briefs: int = 12
    daily_briefs: int = 4
    unsure_events: int = 40
    backlog: int = 1564


def _calls(flow: Flow, settings: Settings) -> list[tuple[str, int, int, int]]:
    """(purpose, priority, calls, tokens per call)."""
    read = flow.documents * (1 - flow.skipped_share)
    batch = settings.llm_batch_documents
    alone = math.ceil(read * flow.long_share)
    return [
        ("qa", 1, flow.questions, 5000),
        ("t2.supervisor", 1, flow.investigations, 2500),
        ("t2", 1, flow.investigations * 6, 4000),
        ("t2.reporter", 1, flow.investigations, 6000),
        ("brief.daily", 2, flow.daily_briefs, 4000),
        ("brief.watchlist", 2, flow.watchlist_briefs, 3500),
        ("claims", 3, alone + math.ceil((read - alone) / batch), 5000),
        ("translate", 5, math.ceil(read * flow.foreign_share / 8), 3500),
        ("classify", 5, math.ceil(flow.unsure_events / 25), 3000),
    ]


def simulate_day(
    settings: Settings,
    flow: Flow | None = None,
    requests_per_day: int = 100,
    tokens_per_minute: int = 8000,
) -> dict[str, Any]:
    flow = flow or Flow()
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    end = clock[0] + timedelta(days=1)
    book = QuotaBook("groq", MemoryStateStore(), settings.llm_reserves, now=lambda: clock[0])
    routes = settings.routes()
    models = sorted({m for r in routes.values() for m in r})
    left = {m: float(requests_per_day) for m in models}

    def seen(model: str) -> None:
        book.observe(
            model,
            {
                "x-ratelimit-limit-requests": str(requests_per_day),
                "x-ratelimit-remaining-requests": str(int(left[model])),
            },
        )

    for model in models:
        seen(model)
    calls = _calls(flow, settings)
    steps = int(timedelta(days=1) / STEP)
    queue: dict[tuple[int, str], deque[datetime]] = {}
    tokens = {purpose: size for purpose, _, _, size in calls}
    tokens["backlog"] = 5000
    arrivals: dict[int, list[tuple[int, str]]] = {}
    for purpose, priority, count, _ in calls:
        for n in range(count):
            arrivals.setdefault(int((n + 0.5) * steps / count), []).append((priority, purpose))
    queue[(4, "backlog")] = deque(
        [clock[0]] * math.ceil(flow.backlog / settings.llm_batch_documents)
    )
    done: Counter[str] = Counter()
    used: Counter[str] = Counter()
    waited: dict[str, float] = {}
    for step in range(steps):
        for key in arrivals.get(step, []):
            queue.setdefault(key, deque()).append(clock[0])
        window = {m: tokens_per_minute * STEP.total_seconds() / 60 for m in models}
        for (priority, purpose), pending in sorted(queue.items()):
            family = "claims" if purpose == "backlog" else purpose
            route = routes.get(family) or routes[family.split(".")[0]]
            while pending:
                chosen = next(
                    (
                        m
                        for m in route
                        if book.ready_at(m, priority) is None and window[m] >= tokens[purpose]
                    ),
                    None,
                )
                if chosen is None:
                    break
                asked = pending.popleft()
                left[chosen] -= 1
                window[chosen] -= tokens[purpose]
                seen(chosen)
                done[purpose] += 1
                used[chosen] += 1
                minutes = (clock[0] - asked).total_seconds() / 60
                waited[purpose] = max(waited.get(purpose, 0.0), minutes)
        clock[0] += STEP
        for model in models:
            earned = requests_per_day * STEP / timedelta(days=1)
            left[model] = min(requests_per_day, left[model] + earned)
            seen(model)
    assert clock[0] == end
    waiting = {purpose: len(q) for (_, purpose), q in queue.items() if q}
    urgent = [purpose for (priority, purpose), q in queue.items() if q and priority <= 3]
    return {
        "calls_by_model": dict(used),
        "done": dict(done),
        "waiting": waiting,
        "longest_wait_minutes": {k: round(v) for k, v in waited.items()},
        "urgent_served": not urgent,  # priorities 1 to 3
        "fits": not waiting,
        "backlog_documents_read": min(flow.backlog, done["backlog"] * settings.llm_batch_documents),
    }
