"""Suite `cache`: may the answer to `a` serve the question `b`?

Same path as in service: same elements (route, countries, actors, absolute dates, language),
then the guards, then the closeness of the two texts. One wrong yes on a trap pair fails."""

from __future__ import annotations

import time
from typing import Any

from synoesis.agents.answer_cache import SAME, compatible, cosine, elements
from synoesis.agents.router import route
from synoesis.core.config import Settings
from synoesis.eval.metrics import SuiteResult, labels, percentile, rate
from synoesis.eval.schemas import CacheItem, load_items


def closeness(items: list[CacheItem], settings: Settings) -> dict[str, tuple[str, float | None]]:
    """For each pair, what stopped it (elements, guards) or the closeness of its texts."""
    from synoesis.api.answers import actors_of
    from synoesis.eval.suites import ROUTING_NOW
    from synoesis.processing.embeddings import embedder_from_settings

    def found(question: str) -> dict[str, Any]:
        decision = route(question, now=ROUTING_NOW)
        return elements(question, decision, actors_of(question), "suite", ROUTING_NOW)

    out: dict[str, tuple[str, float | None]] = {}
    left = []
    for item in items:
        if found(item.a) != found(item.b):
            out[item.id] = ("elements", None)
        elif not compatible(item.a, item.b):
            out[item.id] = ("guards", None)
        else:
            left.append(item)
    if left:
        vectors = embedder_from_settings(settings).embed([t for i in left for t in (i.a, i.b)])
        for n, item in enumerate(left):
            out[item.id] = ("closeness", cosine(vectors[2 * n], vectors[2 * n + 1]))
    return out


def run_cache(settings: Settings) -> SuiteResult:
    items = load_items("cache", CacheItem)
    seen = closeness(items, settings)
    served = {i.id: (seen[i.id][1] or 0.0) >= SAME for i in items}
    same = [i for i in items if i.expected == "same"]
    traps = [i for i in items if i.expected == "trap"]
    wrong = [i for i in traps if served[i.id]]
    rows = [
        {"id": i.id, "expected": i.expected, "stopped_by": seen[i.id][0],
         "closeness": seen[i.id][1]}
        for i in items
        if served[i.id] != (i.expected == "same")
    ]  # fmt: skip
    times = []
    for item in same[:10]:
        started = time.perf_counter()
        closeness([item], settings)
        times.append((time.perf_counter() - started) * 1000)
    test = [i for i in same if i.split == "test"]
    metrics: dict[str, Any] = {
        "false_answers": len(wrong),
        "false_answers_by_kind": {i.kind or "": i.id for i in wrong},
        "same_served": rate(sum(served[i.id] for i in same), len(same)),
        "same_served_test": rate(sum(served[i.id] for i in test), len(test)),
        "traps": len(traps),
        "limit": SAME,
        "latency_p50_ms": round(percentile(times, 0.5) or 0.0, 1),
        "errors": rows,
        **labels(items, {i.id: float(served[i.id] == (i.expected == "same")) for i in items}),
    }
    return SuiteResult(metrics, len(items), "router+embedding")
