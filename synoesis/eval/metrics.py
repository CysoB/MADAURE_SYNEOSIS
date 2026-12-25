"""Pure metric functions (no model, no database)."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from synoesis.eval.schemas import Item

LANGUAGES = ("fr", "en", "ar")


@dataclass
class SuiteResult:
    metrics: dict[str, Any]
    items: int
    model: str | None = None
    prompt_version: str | None = None
    doubt: dict[str, float] = field(default_factory=dict)  # how unsure, by item


def rate(hits: int, total: int) -> float | None:
    """None, never 0, when there is nothing to measure."""
    return round(hits / total, 3) if total else None


def mean(values: Iterable[float]) -> float | None:
    rows = list(values)
    return round(sum(rows) / len(rows), 3) if rows else None


def percentile(values: Sequence[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1)], 1)


def recall_at(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    return len(set(ranked[:k]) & relevant) / min(len(relevant), k)


def ndcg_at(
    ranked: Sequence[str], relevant: set[str], k: int, ideal_hits: int | None = None
) -> float:
    gain = sum(1 / math.log2(i + 2) for i, item in enumerate(ranked[:k]) if item in relevant)
    ideal = sum(1 / math.log2(i + 2) for i in range(min(ideal_hits or len(relevant), k)))
    return gain / ideal if ideal else 0.0


def precision_recall(pairs: Sequence[tuple[str, str]], labels: Sequence[str]) -> dict[str, dict]:
    """`pairs` holds (expected, predicted)."""
    out = {}
    for label in labels:
        tp = sum(e == label and p == label for e, p in pairs)
        predicted = sum(p == label for _, p in pairs)
        support = sum(e == label for e, _ in pairs)
        out[label] = {
            "precision": rate(tp, predicted),
            "recall": rate(tp, support),
            "support": support,
        }
    return out


def f1(precision: float | None, recall: float | None) -> float:
    if not precision or not recall:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def by_language[T: Item](items: list[T], value: Callable[[T], float]) -> dict[str, Any]:
    known = [*LANGUAGES, *sorted({i.language for i in items} - set(LANGUAGES))]
    return {lang: mean(value(i) for i in items if i.language == lang) for lang in known}


def labels(items: Sequence[Item], scores: Mapping[str, float] | None = None) -> dict[str, Any]:
    """Origin of the labels, and the score on those a person validated next to the score on
    the others: a figure measured on proposed labels is not a truth."""
    out: dict[str, Any] = {
        "label_sources": sorted({i.label_source for i in items}),
        "validated_labels": sum(i.validated for i in items),
    }
    if scores is not None:
        split = {"validated": [i for i in items if i.validated]}
        split["seed_auto"] = [i for i in items if not i.validated]
        split["dev"] = [i for i in items if i.split == "dev"]
        split["test"] = [i for i in items if i.split == "test"]
        out["by_label"] = {
            name: {
                "items": len(rows),
                "score": mean(scores[i.id] for i in rows if i.id in scores),
            }
            for name, rows in split.items()
        }
    return out
