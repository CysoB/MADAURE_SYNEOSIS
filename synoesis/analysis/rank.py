"""Rank fusion for search hits. Lexical and vector ranks are combined; neither is dropped."""

from __future__ import annotations


def reciprocal_rank(rank: int, k: int = 60) -> float:
    return 1.0 / (k + rank)


def fuse(lexical: list[str], semantic: list[str]) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for rank, key in enumerate(lexical, start=1):
        scores[key] = scores.get(key, 0.0) + reciprocal_rank(rank)
    for rank, key in enumerate(semantic, start=1):
        scores[key] = scores.get(key, 0.0) + reciprocal_rank(rank)
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)


def overlap_boost(query: str, title: str, score: float) -> float:
    tokens = {part for part in query.lower().split() if len(part) > 2}
    if not tokens:
        return score
    hit = sum(1 for token in tokens if token in title.lower())
    return score + 0.15 * (hit / len(tokens))
