"""Diversity constraint: a wire story republished ten times takes at most N slots."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Protocol


class HasText(Protocol):
    text: str


class HasOrigin(Protocol):
    origin_cluster_id: str


def without_copies[T: HasText](chunks: Sequence[T], threshold: float = 0.8) -> list[T]:
    """Passages in order, minus those that repeat one already kept (two sources, one text)."""
    kept: list[T] = []
    seen: list[set[str]] = []
    for chunk in chunks:
        text = re.sub(r"\W+", " ", chunk.text.casefold())[:1200]
        shingles = {text[i : i + 5] for i in range(0, max(1, len(text) - 4))}
        if any(len(shingles & s) / len(shingles | s) >= threshold for s in seen):
            continue
        kept.append(chunk)
        seen.append(shingles)
    return kept


def limit_per_origin[T: HasOrigin](chunks: Sequence[T], max_per_origin: int, limit: int) -> list[T]:
    counts: dict[str, int] = {}
    selected: list[T] = []
    for chunk in chunks:
        if counts.get(chunk.origin_cluster_id, 0) >= max_per_origin:
            continue
        counts[chunk.origin_cluster_id] = counts.get(chunk.origin_cluster_id, 0) + 1
        selected.append(chunk)
        if len(selected) >= limit:
            break
    return selected
