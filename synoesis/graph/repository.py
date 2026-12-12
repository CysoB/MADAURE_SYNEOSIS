"""Graph API behind one interface. Postgres (source of truth) is the default; Neo4j is an
optional projection used only for edge traversal, node details always come from Postgres."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from synoesis.core.models import Entity, Event, Relation
from synoesis.graph import traversal
from synoesis.graph.model import Edge, Node, Subgraph, is_visible

EDGE_FETCH_LIMIT = 5000


class GraphRepository(Protocol):
    def neighbors(
        self, node_id: str, depth: int, types: set[str] | None, as_of: datetime | None
    ) -> Subgraph: ...

    def path(self, a: str, b: str, max_depth: int, as_of: datetime | None) -> Subgraph | None: ...

    def timeline(self, entity_id: str, as_of: datetime | None) -> list[dict[str, Any]]: ...


TIMELINE_TYPES = frozenset({"participant_in", "located_in"})  # places have events too


def edge_from_row(r: Relation) -> Edge:
    src = r.src_entity_id or r.src_event_id
    dst = r.dst_entity_id or r.dst_event_id
    return Edge(
        id=str(r.id),
        src=str(src),
        dst=str(dst),
        relation_type=r.relation_type,
        weight=r.weight,
        recorded_from=r.recorded_from,
        recorded_to=r.recorded_to,
        valid_from=r.valid_from,
        valid_to=r.valid_to,
        label=r.label,
        epistemic_status=str(r.epistemic_status),
        claim_ids=tuple(str(c) for c in r.claim_ids or ()),
    )


def _uuids(ids: Iterable[str]) -> list[uuid.UUID]:
    out = []
    for value in ids:
        try:
            out.append(uuid.UUID(value))
        except ValueError:
            continue
    return out


class PostgresEdgeSource:
    def __init__(self, session: Session) -> None:
        self.session = session

    def edges_touching(self, node_ids: set[str], types: set[str] | None) -> list[Edge]:
        ids = _uuids(node_ids)
        if not ids:
            return []
        query = select(Relation).where(
            or_(
                Relation.src_entity_id.in_(ids),
                Relation.dst_entity_id.in_(ids),
                Relation.src_event_id.in_(ids),
                Relation.dst_event_id.in_(ids),
            )
        )
        if types:
            query = query.where(Relation.relation_type.in_(types))
        rows = self.session.scalars(query.order_by(Relation.weight.desc()).limit(EDGE_FETCH_LIMIT))
        return [edge_from_row(r) for r in rows]


def load_nodes(session: Session, ids: Iterable[str]) -> dict[str, Node]:
    keys = _uuids(ids)
    nodes: dict[str, Node] = {}
    for e in session.scalars(select(Entity).where(Entity.id.in_(keys))):
        nodes[str(e.id)] = Node(
            str(e.id),
            "entity",
            e.name,
            e.entity_type,
            {
                "qid": e.wikidata_qid,
                "description": e.description,
                "mentions": e.mention_count,
                "first_seen": e.first_seen,
            },
        )
    for ev in session.scalars(select(Event).where(Event.id.in_(keys))):
        nodes[str(ev.id)] = Node(
            str(ev.id),
            "event",
            ev.title,
            ev.category,
            {
                "time_from": ev.time_from,
                "country_code": ev.country_code,
                "confirmation_level": ev.confirmation_level,
                "created_at": ev.created_at,
            },
        )
    return nodes


class _Repository:
    """Shared logic: traversal over `source`, nodes from Postgres."""

    def __init__(self, session: Session, source: traversal.EdgeSource, max_nodes: int) -> None:
        self.session = session
        self.source = source
        self.max_nodes = max_nodes

    def neighbors(
        self, node_id: str, depth: int, types: set[str] | None, as_of: datetime | None
    ) -> Subgraph:
        ids, edges, truncated = traversal.neighbors(
            self.source, node_id, depth, types, as_of, self.max_nodes
        )
        nodes = load_nodes(self.session, ids)
        return Subgraph(list(nodes.values()), edges, truncated)

    def path(self, a: str, b: str, max_depth: int, as_of: datetime | None) -> Subgraph | None:
        hops = traversal.path(self.source, a, b, max_depth, None, as_of)
        if hops is None:
            return None
        ids = {a, b} | {n for e in hops for n in (e.src, e.dst)}
        nodes = load_nodes(self.session, ids)
        return Subgraph(list(nodes.values()), hops)

    def timeline(self, entity_id: str, as_of: datetime | None) -> list[dict[str, Any]]:
        edges = [
            e
            for e in self.source.edges_touching({entity_id}, set(TIMELINE_TYPES))
            if is_visible(e, as_of)
        ]
        nodes = load_nodes(self.session, {e.other(entity_id) for e in edges})
        items = []
        for edge in edges:
            node = nodes.get(edge.other(entity_id))
            if node is None or node.kind != "event":
                continue
            items.append(
                {
                    "event_id": node.id,
                    "title": node.label,
                    "category": node.type,
                    "time_from": node.attributes.get("time_from"),
                    "confirmation_level": node.attributes.get("confirmation_level"),
                    "recorded_from": edge.recorded_from,
                    "weight": edge.weight,
                }
            )
        return sorted(items, key=lambda i: i["time_from"] or i["recorded_from"])


class PostgresGraphRepository(_Repository):
    def __init__(self, session: Session, max_nodes: int = 300) -> None:
        super().__init__(session, PostgresEdgeSource(session), max_nodes)


class Neo4jEdgeSource:
    """Edges read from the Neo4j projection (one relationship per edge version)."""

    def __init__(self, driver: Any) -> None:
        self.driver = driver

    def edges_touching(self, node_ids: set[str], types: set[str] | None) -> list[Edge]:
        query = (
            "MATCH (n:Node)-[r:REL]-(m:Node) WHERE n.id IN $ids "
            "AND ($types IS NULL OR r.type IN $types) "
            "RETURN DISTINCT r, startNode(r).id AS src, endNode(r).id AS dst "
            "ORDER BY r.weight DESC LIMIT $limit"
        )
        records, _, _ = self.driver.execute_query(
            query, ids=list(node_ids), types=list(types) if types else None, limit=EDGE_FETCH_LIMIT
        )
        return [
            Edge(
                id=r["r"]["id"],
                src=r["src"],
                dst=r["dst"],
                relation_type=r["r"]["type"],
                weight=r["r"]["weight"],
                recorded_from=r["r"]["recorded_from"].to_native(),
                recorded_to=r["r"]["recorded_to"].to_native()
                if r["r"].get("recorded_to")
                else None,
                label=r["r"].get("label"),
                epistemic_status=r["r"].get("epistemic_status", "reported_claim"),
            )
            for r in records
        ]


class Neo4jGraphRepository(_Repository):
    def __init__(self, session: Session, driver: Any, max_nodes: int = 300) -> None:
        super().__init__(session, Neo4jEdgeSource(driver), max_nodes)
