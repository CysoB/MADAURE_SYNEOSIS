"""Graph value objects and the single definition of "what did we know at date D"."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

NodeKind = Literal["entity", "event"]
RELATION_TYPES = (
    "participant_in",
    "located_in",
    "co_mentioned",
    "related_event",
    "claim",
    "stance",
)


@dataclass(frozen=True)
class Edge:
    id: str
    src: str
    dst: str
    relation_type: str
    weight: float
    recorded_from: datetime
    recorded_to: datetime | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    label: str | None = None
    epistemic_status: str = "reported_claim"
    claim_ids: tuple[str, ...] = ()

    def other(self, node_id: str) -> str:
        return self.dst if self.src == node_id else self.src


@dataclass(frozen=True)
class Node:
    id: str
    kind: NodeKind
    label: str
    type: str  # entity type or event category
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class Subgraph:
    nodes: list[Node]
    edges: list[Edge]
    truncated: bool = False


def is_visible(edge: Edge, as_of: datetime | None) -> bool:
    """Recorded time: without `as_of`, the current knowledge (open edges); with `as_of`, the
    edges the system held at that date (recorded before, not yet retracted)."""
    if as_of is None:
        return edge.recorded_to is None
    return edge.recorded_from <= as_of and (edge.recorded_to is None or edge.recorded_to > as_of)
