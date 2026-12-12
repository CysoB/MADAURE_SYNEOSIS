"""Diversity constraint: a wire story republished ten times takes at most N slots."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class HasOrigin(Protocol):
    origin_cluster_id: str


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
