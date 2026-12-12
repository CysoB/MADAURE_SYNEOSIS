"""R5 vital tests: neighbors at depth 2 with `as_of`, bounded shortest path."""

from __future__ import annotations

from datetime import UTC, datetime

from synoesis.graph.model import Edge
from synoesis.graph.traversal import neighbors, path

D1 = datetime(2026, 12, 1, tzinfo=UTC)
D5 = datetime(2026, 12, 5, tzinfo=UTC)
D9 = datetime(2026, 12, 9, tzinfo=UTC)


class MemoryEdges:
    def __init__(self, edges: list[Edge]) -> None:
        self.edges = edges

    def edges_touching(self, node_ids: set[str], types: set[str] | None) -> list[Edge]:
        return [
            e
            for e in self.edges
            if (e.src in node_ids or e.dst in node_ids)
            and (types is None or e.relation_type in types)
        ]


def edge(
    src: str,
    dst: str,
    recorded: datetime,
    *,
    retracted: datetime | None = None,
    rtype: str = "participant_in",
) -> Edge:
    return Edge(f"{src}-{dst}", src, dst, rtype, 1.0, recorded, retracted)


GRAPH = MemoryEdges(
    [
        edge("minister", "summit", D1),
        edge("summit", "algiers", D1, rtype="located_in"),
        edge("president", "summit", D1),
        edge("general", "summit", D9),  # learnt on Dec 9
        edge("minister", "old-event", D1, retracted=D5),  # retracted on Dec 5
        edge("algiers", "far", D1, rtype="located_in"),
    ]
)


def test_neighbors_depth_two_respect_as_of() -> None:
    now, _, _ = neighbors(GRAPH, "minister", depth=2)
    assert now == {"minister", "summit", "algiers", "president", "general"}

    known_on_dec_3, edges, _ = neighbors(GRAPH, "minister", depth=2, as_of=D1.replace(day=3))
    assert "general" not in known_on_dec_3  # recorded after the as_of date
    assert "old-event" in known_on_dec_3  # still held on Dec 3, retracted later
    assert all(e.recorded_from <= D1.replace(day=3) for e in edges)
    assert "far" not in known_on_dec_3  # three hops away


def test_neighbors_filter_by_type_and_limit_nodes() -> None:
    nodes, _, _ = neighbors(GRAPH, "summit", depth=1, types={"located_in"})
    assert nodes == {"summit", "algiers"}
    limited, _, truncated = neighbors(GRAPH, "summit", depth=1, max_nodes=2)
    assert len(limited) == 2 and truncated


def test_path_is_bounded() -> None:
    hops = path(GRAPH, "minister", "far", max_depth=3)
    assert hops is not None and [h.dst for h in hops] == ["summit", "algiers", "far"]
    assert path(GRAPH, "minister", "far", max_depth=2) is None
    assert path(GRAPH, "general", "president", as_of=D5) is None  # general unknown on Dec 5
