"""Breadth-first traversals over any edge source (Postgres or Neo4j), with node limits."""

from __future__ import annotations

from collections import deque
from datetime import datetime
from typing import Protocol

from synoesis.graph.model import Edge, is_visible

MAX_DEPTH = 2
MAX_PATH_DEPTH = 3


class EdgeSource(Protocol):
    def edges_touching(self, node_ids: set[str], types: set[str] | None) -> list[Edge]:
        """Every version of the edges incident to `node_ids` (time filtering is done here)."""
        ...


def _visible(
    source: EdgeSource, frontier: set[str], types: set[str] | None, as_of: datetime | None
) -> list[Edge]:
    return [e for e in source.edges_touching(frontier, types) if is_visible(e, as_of)]


def neighbors(
    source: EdgeSource,
    start: str,
    depth: int = 1,
    types: set[str] | None = None,
    as_of: datetime | None = None,
    max_nodes: int = 300,
) -> tuple[set[str], list[Edge], bool]:
    """Nodes and edges within `depth` (<= 2) hops; `truncated` when `max_nodes` was hit."""
    depth = max(1, min(depth, MAX_DEPTH))
    seen, frontier = {start}, {start}
    edges: dict[str, Edge] = {}
    truncated = False
    for _ in range(depth):
        next_frontier: set[str] = set()
        for edge in sorted(_visible(source, frontier, types, as_of), key=lambda e: -e.weight):
            for node in (edge.src, edge.dst):
                if node not in seen:
                    if len(seen) >= max_nodes:
                        truncated = True
                        continue
                    seen.add(node)
                    next_frontier.add(node)
            if edge.src in seen and edge.dst in seen:
                edges[edge.id] = edge
        frontier = next_frontier
        if not frontier:
            break
    return seen, list(edges.values()), truncated


def path(
    source: EdgeSource,
    a: str,
    b: str,
    max_depth: int = MAX_PATH_DEPTH,
    types: set[str] | None = None,
    as_of: datetime | None = None,
    max_nodes: int = 2000,
) -> list[Edge] | None:
    """Shortest path (in hops) from `a` to `b`, at most `max_depth` edges, or None."""
    if a == b:
        return []
    parent: dict[str, Edge | None] = {a: None}
    queue: deque[tuple[str, int]] = deque([(a, 0)])
    while queue:
        node, dist = queue.popleft()
        if dist >= min(max_depth, MAX_PATH_DEPTH):
            continue
        for edge in _visible(source, {node}, types, as_of):
            nxt = edge.other(node)
            if nxt in parent:
                continue
            parent[nxt] = edge
            if nxt == b:
                hops: list[Edge] = []
                cur = b
                while (step := parent[cur]) is not None:
                    hops.append(step)
                    cur = step.other(cur)
                return list(reversed(hops))
            if len(parent) >= max_nodes:
                return None
            queue.append((nxt, dist + 1))
    return None
