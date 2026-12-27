"""Phase 3 reads: correlations, entity history, media comparison, jobs, quality."""

from __future__ import annotations

import itertools
import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import or_, select

from synoesis.analysis.media import compare_event
from synoesis.core.db import session_scope
from synoesis.core.models import (
    AnalysisJob,
    Claim,
    Document,
    Entity,
    Event,
    EventCorrelation,
    QualityRun,
    Relation,
)
from synoesis.graph.model import Edge, is_visible

router = APIRouter(tags=["analysis"])


def _key(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise HTTPException(404, "unknown id") from exc


def _edge(row: Relation) -> Edge:
    return Edge(
        id=str(row.id),
        src=str(row.src_entity_id or row.src_event_id),
        dst=str(row.dst_entity_id or row.dst_event_id),
        relation_type=row.relation_type,
        weight=row.weight,
        recorded_from=row.recorded_from,
        recorded_to=row.recorded_to,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        label=row.label,
        epistemic_status=str(getattr(row.epistemic_status, "value", row.epistemic_status)),
        claim_ids=tuple(str(item) for item in row.claim_ids or []),
    )


@router.get("/correlations")
def list_correlations(
    kind: str | None = None,
    category: str | None = None,
    event_id: str | None = None,
    limit: int = Query(40, ge=1, le=100),
) -> dict:
    with session_scope(readonly=True) as session:
        query = select(EventCorrelation).where(EventCorrelation.recorded_to.is_(None))
        if kind:
            query = query.where(EventCorrelation.kind == kind)
        if event_id:
            key = _key(event_id)
            query = query.where(
                or_(EventCorrelation.left_event_id == key, EventCorrelation.right_event_id == key)
            )
        rows = list(
            session.scalars(query.order_by(EventCorrelation.confidence.desc()).limit(limit * 3))
        )
        events = {
            row.id: row
            for row in session.scalars(
                select(Event).where(
                    Event.id.in_(
                        {item.left_event_id for item in rows}
                        | {item.right_event_id for item in rows}
                        or {uuid.uuid4()}
                    )
                )
            )
        }
        names = {
            row.id: row.name
            for row in session.scalars(
                select(Entity).where(
                    Entity.id.in_(
                        {node for item in rows for node in item.shared_entity_ids} or {uuid.uuid4()}
                    )
                )
            )
        }
    items = []
    for row in rows:
        left = events.get(row.left_event_id)
        right = events.get(row.right_event_id)
        if left is None or right is None:
            continue
        if category and category not in {left.category, right.category}:
            continue
        floor = datetime(2026, 9, 1, tzinfo=__import__("datetime").UTC)
        left_old = left.time_from is not None and left.time_from < floor
        right_old = right.time_from is not None and right.time_from < floor
        if left_old and right_old:
            continue
        items.append(
            {
                "id": str(row.id),
                "kind": row.kind,
                "confidence": row.confidence,
                "explanation": row.explanation,
                "epistemic_status": str(row.epistemic_status),
                "sources": row.source_ids,
                "entities": [names.get(node, str(node)) for node in row.shared_entity_ids],
                "left": {
                    "id": str(left.id),
                    "title": left.title,
                    "category": left.category,
                    "time": left.time_from.isoformat() if left.time_from else None,
                },
                "right": {
                    "id": str(right.id),
                    "title": right.title,
                    "category": right.category,
                    "time": right.time_from.isoformat() if right.time_from else None,
                },
                "temporal_scope": (
                    "historical_context" if left_old or right_old else "analysis_window"
                ),
                "temporal_note": (
                    "Un des événements est antérieur au 1er septembre 2026. Le lien est un "
                    "contexte historique, pas un événement de la période analysée."
                    if left_old or right_old
                    else "Les deux événements appartiennent à la période analysée."
                ),
            }
        )
        if len(items) >= limit:
            break
    items.sort(key=lambda item: item["left"]["time"] or "")
    return {
        "note": "Une similarité thématique n'est pas une causalité. La causalité n'apparaît "
        "que si une assertion collectée l'énonce.",
        "items": items,
    }


@router.get("/entities/{entity_id}/history")
def entity_history(
    entity_id: str,
    at: datetime | None = None,
    compare: datetime | None = None,
) -> dict:
    key = _key(entity_id)
    with session_scope(readonly=True) as session:
        entity = session.get(Entity, key)
        if entity is None:
            raise HTTPException(404, "unknown entity")
        rows = list(
            session.scalars(
                select(Relation).where(
                    or_(Relation.src_entity_id == key, Relation.dst_entity_id == key)
                )
            )
        )
        events = list(
            session.scalars(
                select(Event)
                .where(Event.entity_ids.contains([key]))
                .order_by(Event.time_from.asc())
                .limit(40)
            )
        )
        claim_ids = {claim_id for row in rows for claim_id in (row.claim_ids or [])}
        claims = {
            claim.id: claim
            for claim in session.scalars(
                select(Claim).where(Claim.id.in_(claim_ids or {uuid.uuid4()}))
            )
        }
        documents = {
            doc.id: doc
            for doc in session.scalars(
                select(Document).where(
                    Document.id.in_(
                        {claim.document_id for claim in claims.values()} or {uuid.uuid4()}
                    )
                )
            )
        }
        others = {
            row.id: row.name
            for row in session.scalars(
                select(Entity).where(
                    Entity.id.in_(
                        {
                            node
                            for row in rows
                            for node in (row.src_entity_id, row.dst_entity_id)
                            if node and node != key
                        }
                        or {key}
                    )
                )
            )
        }

    def visible(row: Relation, moment: datetime | None) -> bool:
        return is_visible(_edge(row), moment)

    current = [row for row in rows if visible(row, at)]
    previous = [row for row in rows if compare is not None and visible(row, compare)]
    current_keys = {row.edge_key for row in current}
    previous_keys = {row.edge_key for row in previous}

    def pack(row: Relation) -> dict:
        other = row.dst_entity_id if row.src_entity_id == key else row.src_entity_id
        sources = []
        for claim_id in row.claim_ids or []:
            claim = claims.get(claim_id)
            if claim is None:
                continue
            document = documents.get(claim.document_id)
            if document is None:
                continue
            sources.append(
                {
                    "source_id": document.source_id,
                    "title": document.title,
                    "url": document.url,
                    "quote": (claim.quote or claim.text or "")[:220],
                }
            )
        return {
            "edge_key": row.edge_key,
            "type": row.relation_type,
            "label": row.label,
            "other_id": str(other) if other else None,
            "other_name": others.get(other, str(other) if other else ""),
            "confidence": row.confidence,
            "valid_from": row.valid_from.isoformat() if row.valid_from else None,
            "recorded_from": row.recorded_from.isoformat(),
            "recorded_to": row.recorded_to.isoformat() if row.recorded_to else None,
            "sources": sources[:4],
        }

    stance_changes = []
    by_key: dict[str, list[Relation]] = {}
    for row in rows:
        if row.relation_type == "stance":
            by_key.setdefault(row.edge_key, []).append(row)
    for versions in by_key.values():
        versions.sort(key=lambda row: row.recorded_from)
        for before, after in itertools.pairwise(versions):
            if before.label != after.label:
                stance_changes.append(
                    {
                        "from": before.label,
                        "to": after.label,
                        "at": after.recorded_from.isoformat(),
                        "sources": pack(after)["sources"],
                    }
                )
    return {
        "entity": {"id": str(entity.id), "name": entity.name, "type": entity.entity_type},
        "at": at.isoformat() if at else None,
        "compare": compare.isoformat() if compare else None,
        "relations": [pack(row) for row in current],
        "appeared": [pack(row) for row in current if row.edge_key not in previous_keys]
        if compare
        else [],
        "disappeared": [pack(row) for row in previous if row.edge_key not in current_keys],
        "stance_changes": stance_changes,
        "events": [
            {
                "id": str(event.id),
                "title": event.title,
                "category": event.category,
                "time": event.time_from.isoformat() if event.time_from else None,
            }
            for event in events
        ],
    }


@router.get("/events/{event_id}/media")
def event_media(event_id: str) -> dict:
    key = _key(event_id)
    with session_scope(readonly=True) as session:
        payload = compare_event(session, key)
    if payload is None:
        raise HTTPException(404, "unknown event")
    return payload


@router.get("/analysis/jobs")
def analysis_jobs(kind: str | None = None) -> list[dict]:
    with session_scope(readonly=True) as session:
        query = select(AnalysisJob).order_by(AnalysisJob.started_at.desc()).limit(8)
        if kind:
            query = query.where(AnalysisJob.kind == kind)
        rows = list(session.scalars(query))
    return [
        {
            "id": str(row.id),
            "kind": row.kind,
            "status": row.status,
            "processed": row.processed,
            "total": row.total,
            "skipped": row.skipped,
            "errors": row.errors,
            "detail": row.detail,
            "started_at": row.started_at.isoformat(),
            "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        }
        for row in rows
    ]


@router.get("/quality")
def latest_quality() -> dict:
    with session_scope(readonly=True) as session:
        row = session.scalar(select(QualityRun).order_by(QualityRun.at.desc()).limit(1))
    if row is None:
        return {"metrics": None, "notes": "Aucune évaluation enregistrée."}
    return {"at": row.at.isoformat(), "metrics": row.metrics, "notes": row.notes}
