"""Idempotent writes of bi-temporal edges. `edge_key` names the logical edge; the open
version (recorded_to IS NULL) accumulates weight and supporting claims. Retracting closes
the open version (recorded_to = now), so "what did we know at D" stays answerable."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from synoesis.core.models import EpistemicStatus, Relation
from synoesis.core.outbox import GRAPH_CHANGED, enqueue

NodeRef = tuple[str, uuid.UUID]  # ("entity" | "event", id)
# extractor, model, prompt_version of what produced the edge.
Provenance = tuple[str, str | None, str | None]
RULE_PROVENANCE: Provenance = ("rule", None, None)


def _columns(prefix: str, ref: NodeRef) -> dict[str, uuid.UUID]:
    kind, node_id = ref
    return {f"{prefix}_{kind}_id": node_id}


def upsert_edge(
    session: Session,
    relation_type: str,
    src: NodeRef,
    dst: NodeRef,
    *,
    weight: float = 1.0,
    claim_id: uuid.UUID | None = None,
    valid_from: datetime | None = None,
    label: str | None = None,
    epistemic_status: EpistemicStatus = EpistemicStatus.reported_claim,
    project: bool = False,
    key_suffix: str = "",
    provenance: Provenance = RULE_PROVENANCE,
) -> None:
    key = f"{relation_type}:{src[1]}:{dst[1]}{key_suffix}"[:200]
    values = {
        "id": uuid.uuid4(),
        "edge_key": key,
        "relation_type": relation_type,
        "label": label,
        "weight": weight,
        "valid_from": valid_from,
        "recorded_from": datetime.now(UTC),
        "epistemic_status": epistemic_status,
        "claim_ids": [claim_id] if claim_id else [],
        "extractor": provenance[0],
        "model": provenance[1],
        "prompt_version": provenance[2],
        **_columns("src", src),
        **_columns("dst", dst),
    }
    base = insert(Relation).values(**values)
    statement = base.on_conflict_do_update(
        index_elements=["edge_key"],
        index_where=text("recorded_to IS NULL"),
        set_={
            "weight": Relation.weight + base.excluded.weight,
            "claim_ids": func.array_cat(Relation.claim_ids, base.excluded.claim_ids),
            "valid_from": func.least(Relation.valid_from, base.excluded.valid_from),
        },
    ).returning(Relation.id)
    relation_id = session.scalar(statement)
    if project and relation_id:
        enqueue(session, "relation", str(relation_id), GRAPH_CHANGED)


def retract_edge(session: Session, edge_key: str, project: bool = False) -> int:
    rows = session.execute(
        update(Relation)
        .where(Relation.edge_key == edge_key, Relation.recorded_to.is_(None))
        .values(recorded_to=datetime.now(UTC))
        .returning(Relation.id)
    ).all()
    if project:
        for (relation_id,) in rows:
            enqueue(session, "relation", str(relation_id), GRAPH_CHANGED)
    return len(rows)
