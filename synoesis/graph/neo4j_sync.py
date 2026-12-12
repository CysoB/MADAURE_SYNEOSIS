"""Optional Neo4j projection (profile `graph`), fed by `graph.changed` outbox events.
Idempotent: nodes and relationships are MERGEd by id, so replaying an event is harmless.
`rebuild` re-enqueues every relation to rebuild the projection from Postgres."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.models import Relation
from synoesis.core.outbox import GRAPH_CHANGED, SqlOutboxStore, enqueue
from synoesis.graph.repository import edge_from_row, load_nodes

log = logging.getLogger(__name__)

_UPSERT = """
MERGE (a:Node {id: $src}) SET a.kind = $src_kind, a.label = $src_label, a.type = $src_type
MERGE (b:Node {id: $dst}) SET b.kind = $dst_kind, b.label = $dst_label, b.type = $dst_type
MERGE (a)-[r:REL {id: $id}]->(b)
SET r.type = $type, r.weight = $weight, r.label = $label, r.epistemic_status = $status,
    r.recorded_from = datetime($recorded_from),
    r.recorded_to = CASE WHEN $recorded_to IS NULL THEN null ELSE datetime($recorded_to) END
"""


def build_driver(settings: Settings) -> Any:
    from neo4j import GraphDatabase

    driver = GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password.get_secret_value())
    )
    driver.execute_query(
        "CREATE CONSTRAINT node_id IF NOT EXISTS FOR (n:Node) REQUIRE n.id IS UNIQUE"
    )
    return driver


def project_relation(driver: Any, session: Session, relation_id: str) -> None:
    row = session.get(Relation, uuid.UUID(relation_id))
    if row is None:
        return
    edge = edge_from_row(row)
    nodes = load_nodes(session, {edge.src, edge.dst})
    src, dst = nodes.get(edge.src), nodes.get(edge.dst)
    if src is None or dst is None:
        return
    driver.execute_query(
        _UPSERT,
        src=src.id,
        src_kind=src.kind,
        src_label=src.label,
        src_type=src.type,
        dst=dst.id,
        dst_kind=dst.kind,
        dst_label=dst.label,
        dst_type=dst.type,
        id=edge.id,
        type=edge.relation_type,
        weight=edge.weight,
        label=edge.label,
        status=edge.epistemic_status,
        recorded_from=edge.recorded_from.isoformat(),
        recorded_to=edge.recorded_to.isoformat() if edge.recorded_to else None,
    )


def drain_graph_outbox(settings: Settings, driver: Any | None = None) -> int:
    from synoesis.core.db import session_scope

    driver = driver or build_driver(settings)
    total = 0
    while True:
        with session_scope() as session:
            store = SqlOutboxStore(session)
            events = store.fetch_pending(200, (GRAPH_CHANGED,))
            for event in events:
                try:
                    project_relation(driver, session, event.aggregate_id)
                    store.mark_done(event.id)
                    total += 1
                except Exception as exc:
                    log.warning("neo4j projection failed for %s: %s", event.aggregate_id, exc)
                    store.mark_failed(event.id, f"{type(exc).__name__}: {exc}")
        if not events:
            return total


def rebuild(session: Session) -> int:
    count = 0
    for relation_id in session.scalars(select(Relation.id)):
        enqueue(session, "relation", str(relation_id), GRAPH_CHANGED)
        count += 1
    return count
