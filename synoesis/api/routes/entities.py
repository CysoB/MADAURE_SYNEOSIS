from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from synoesis.api.queries import ENTITY_LAT, ENTITY_LON, entity_out
from synoesis.api.routes.events import _uuid
from synoesis.api.schemas import (
    EntityDetail,
    EntityOut,
    GraphEdge,
    GraphNode,
    GraphOut,
    Page,
    TimelineItem,
)
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import AuditLog, Entity, EntityMerge, Event
from synoesis.enrich.entity_merge import merge, split, undo
from synoesis.graph.model import RELATION_TYPES, Subgraph
from synoesis.graph.repository import (
    GraphRepository,
    Neo4jGraphRepository,
    PostgresGraphRepository,
)

router = APIRouter(tags=["entities", "graph"])


@lru_cache(maxsize=1)
def _neo4j_driver() -> Any:
    from synoesis.graph.neo4j_sync import build_driver

    return build_driver(get_settings())


def graph_repository() -> Iterator[GraphRepository]:
    """Postgres is the source of truth; Neo4j is an optional projection (GRAPH_BACKEND)."""
    settings = get_settings()
    with session_scope(readonly=True) as session:
        if settings.graph_backend == "neo4j":
            yield Neo4jGraphRepository(session, _neo4j_driver(), settings.graph_max_nodes)
        else:
            yield PostgresGraphRepository(session, settings.graph_max_nodes)


Repo = Annotated[GraphRepository, Depends(graph_repository)]


def _types(types: list[str] | None) -> set[str] | None:
    if not types:
        return None
    unknown = set(types) - set(RELATION_TYPES)
    if unknown:
        raise HTTPException(422, f"unknown relation types: {sorted(unknown)}")
    return set(types)


def graph_out(sub: Subgraph, as_of: datetime | None) -> GraphOut:
    return GraphOut(
        nodes=[
            GraphNode(id=n.id, kind=n.kind, label=n.label, type=n.type, attributes=n.attributes)
            for n in sub.nodes
        ],
        edges=[
            GraphEdge(
                id=e.id,
                source=e.src,
                target=e.dst,
                type=e.relation_type,
                label=e.label,
                weight=e.weight,
                epistemic_status=e.epistemic_status,
                valid_from=e.valid_from,
                recorded_from=e.recorded_from,
                recorded_to=e.recorded_to,
                claim_ids=list(e.claim_ids),
            )
            for e in sub.edges
        ],
        truncated=sub.truncated,
        as_of=as_of,
    )


class MergeRequest(BaseModel):
    into: uuid.UUID = Field(description="Entity that stays")
    reason: str = Field(min_length=3, max_length=400)


class SplitRequest(BaseModel):
    surface: str = Field(min_length=2, max_length=300, description="Name whose mentions leave")


class MergeRow(BaseModel):
    id: uuid.UUID
    kept_id: uuid.UUID
    kept: str
    merged_id: uuid.UUID
    merged: str
    actor: str
    reason: str
    mentions: int
    created_at: datetime
    undone_at: datetime | None


def _merge_row(session: Session, row: EntityMerge) -> MergeRow:
    kept = session.get(Entity, row.kept_id)
    return MergeRow(
        id=row.id, kept_id=row.kept_id, kept=kept.name if kept else "?", merged_id=row.merged_id,
        merged=row.snapshot["merged"]["name"], actor=row.actor, reason=row.reason,
        mentions=row.snapshot["merged"]["mention_count"] or 0, created_at=row.created_at,
        undone_at=row.undone_at,
    )  # fmt: skip


def _audit(session: Session, action: str, target: str, details: dict[str, Any]) -> None:
    session.add(AuditLog(actor="analyst", action=action, target=target, details=details))


@router.get("/entities/merges")
def list_merges(
    entity_id: uuid.UUID | None = None, limit: int = Query(50, ge=1, le=200)
) -> list[MergeRow]:
    query = select(EntityMerge).order_by(EntityMerge.created_at.desc()).limit(limit)
    if entity_id:
        query = query.where(
            or_(EntityMerge.kept_id == entity_id, EntityMerge.merged_id == entity_id)
        )
    with session_scope(readonly=True) as session:
        return [_merge_row(session, row) for row in session.scalars(query)]


@router.post("/entities/merges/{merge_id}/undo")
def undo_merge(merge_id: uuid.UUID) -> MergeRow:
    with session_scope() as session:
        row = session.get(EntityMerge, merge_id, with_for_update=True)
        if row is None:
            raise HTTPException(404, "merge not found")
        try:
            undo(session, row)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        _audit(session, "entity.merge_undone", str(merge_id), {"merged": str(row.merged_id)})
        return _merge_row(session, row)


@router.post("/entities/{entity_id}/merge")
def merge_entity(entity_id: uuid.UUID, request: MergeRequest) -> MergeRow:
    with session_scope() as session:
        merged = session.get(Entity, entity_id, with_for_update=True)
        kept = session.get(Entity, request.into, with_for_update=True)
        if merged is None or kept is None:
            raise HTTPException(404, "entity not found")
        try:
            row = merge(session, kept, merged, "analyst", request.reason)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        _audit(session, "entity.merge", str(kept.id), {"merged": str(merged.id)})
        session.flush()
        session.refresh(row)
        return _merge_row(session, row)


@router.post("/entities/{entity_id}/split")
def split_entity(entity_id: uuid.UUID, request: SplitRequest) -> EntityOut:
    with session_scope() as session:
        entity = session.get(Entity, entity_id, with_for_update=True)
        if entity is None:
            raise HTTPException(404, "entity not found")
        try:
            fresh = split(session, entity, request.surface)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        _audit(session, "entity.split", str(entity_id), {"new": str(fresh.id)})
        return entity_out(fresh, None, None)


@router.get("/entities")
def list_entities(
    q: str | None = Query(None, max_length=200),
    type: list[str] | None = Query(None),
    country: str | None = None,
    linked_only: bool = False,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Page[EntityOut]:
    query = select(Entity).where(Entity.meta["merged_into"].astext.is_(None))
    if q:
        pattern = f"%{q}%"
        query = query.where(
            or_(
                Entity.name.ilike(pattern), func.array_to_string(Entity.aliases, " ").ilike(pattern)
            )
        )
    if type:
        query = query.where(Entity.entity_type.in_(type))
    if country:
        query = query.where(Entity.country_code == country.upper())
    if linked_only:
        query = query.where(Entity.wikidata_qid.is_not(None))
    with session_scope(readonly=True) as session:
        total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = session.execute(
            query.add_columns(ENTITY_LAT, ENTITY_LON)
            .order_by(Entity.mention_count.desc(), Entity.id)
            .limit(limit)
            .offset(offset)
        ).all()
        items = [entity_out(e, lat, lon) for e, lat, lon in rows]
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.get("/entities/{entity_id}")
def get_entity(entity_id: str) -> EntityDetail:
    key = _uuid(entity_id)
    with session_scope(readonly=True) as session:
        row = session.execute(
            select(Entity, ENTITY_LAT, ENTITY_LON).where(Entity.id == key)
        ).one_or_none()
        if row is None:
            raise HTTPException(404, "unknown entity")
        entity, lat, lon = row
        events = session.scalar(
            select(func.count()).select_from(Event).where(Event.entity_ids.contains([key]))
        )
        return EntityDetail(
            **entity_out(entity, lat, lon).model_dump(),
            link_confidence=entity.link_confidence,
            geonames_id=entity.geonames_id,
            events=events or 0,
        )


@router.get("/entities/{entity_id}/timeline")
def entity_timeline(
    entity_id: str, repo: Repo, as_of: datetime | None = None
) -> list[TimelineItem]:
    _uuid(entity_id)
    return [TimelineItem(**item) for item in repo.timeline(entity_id, as_of)]


@router.get("/graph/neighbors")
def graph_neighbors(
    repo: Repo,
    entity_id: str,
    depth: int = Query(1, ge=1, le=2),
    types: list[str] | None = Query(None),
    as_of: datetime | None = Query(None, description="What the system knew at this date"),
) -> GraphOut:
    _uuid(entity_id)
    return graph_out(repo.neighbors(entity_id, depth, _types(types), as_of), as_of)


@router.get("/graph/path")
def graph_path(
    repo: Repo,
    source: str,
    target: str,
    max_depth: int = Query(3, ge=1, le=3),
    as_of: datetime | None = None,
) -> GraphOut:
    _uuid(source), _uuid(target)
    sub = repo.path(source, target, max_depth, as_of)
    if sub is None:
        raise HTTPException(404, f"no path within {max_depth} hops")
    return graph_out(sub, as_of)
