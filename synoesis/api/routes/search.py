"""Hybrid search: lexical hits and vector chunks, fused and lightly reranked."""

from __future__ import annotations

import re
import uuid
from datetime import datetime

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import or_, select

from synoesis.analysis.rank import fuse, overlap_boost
from synoesis.analysis.synonyms import expand, mentions
from synoesis.api.deps import get_qa_service
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import Claim, Document, Entity, Event, Relation
from synoesis.enrich.events import cosine
from synoesis.retrieval.hybrid_search import SearchFilters

router = APIRouter(tags=["search"])


class SearchHit(BaseModel):
    kind: str
    id: str
    title: str
    score: float | None = None
    detail: str | None = None


class SearchOut(BaseModel):
    query: str
    semantic: bool
    hits: list[SearchHit]


@router.get("/search")
def search(
    q: str = Query(min_length=2, max_length=200),
    semantic: bool = False,
    category: str | None = None,
    country: str | None = None,
    tone: str | None = None,
    source_id: str | None = None,
    relation: str | None = None,
    similar_to: str | None = None,
    min_confidence: float | None = Query(None, ge=0, le=1),
    limit: int = Query(20, ge=1, le=50),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> SearchOut:
    terms = expand(q)
    pattern = f"%{q}%"
    word = re.compile(rf"(?<!\w){re.escape(q)}(?!\w)", re.I)
    lexical: list[SearchHit] = []
    with session_scope(readonly=True) as session:
        clauses = []
        for term in terms:
            like = f"%{term}%"
            clauses.append(Event.title.ilike(like))
            clauses.append(Event.description.ilike(like))
        events = select(Event).where(or_(*clauses))
        if category:
            events = events.where(Event.category == category)
        if country:
            events = events.where(Event.country_code == country.upper())
        if tone:
            events = events.where(Event.tone == tone)
        if min_confidence is not None:
            events = events.where(Event.confidence >= min_confidence)
        if date_from:
            events = events.where(Event.time_from >= date_from)
        if date_to:
            events = events.where(Event.time_from <= date_to)
        if source_id:
            sourced = (
                select(Claim.event_id)
                .join(Document, Document.id == Claim.document_id)
                .where(Document.source_id == source_id, Claim.event_id.is_not(None))
            )
            events = events.where(Event.id.in_(sourced))
        for event in session.scalars(events.order_by(Event.updated_at.desc()).limit(limit * 3)):
            blob = f"{event.title} {event.description or ''}"
            if not mentions(q, blob):
                continue
            lexical.append(
                SearchHit(kind="event", id=str(event.id), title=event.title, detail=event.tone)
            )
            if len([hit for hit in lexical if hit.kind == "event"]) >= limit:
                break
        for entity in session.scalars(
            select(Entity).where(Entity.name.ilike(pattern)).order_by(Entity.name).limit(limit * 3)
        ):
            if not mentions(q, entity.name) and not word.search(entity.name):
                continue
            lexical.append(
                SearchHit(
                    kind="entity", id=str(entity.id), title=entity.name, detail=entity.entity_type
                )
            )
            if len([hit for hit in lexical if hit.kind == "entity"]) >= limit:
                break
        relation_query = select(Relation).where(Relation.recorded_to.is_(None))
        if relation:
            relation_query = relation_query.where(
                or_(Relation.relation_type == relation, Relation.label.ilike(f"%{relation}%"))
            )
        else:
            relation_query = relation_query.where(
                Relation.relation_type == "stance",
                Relation.label.ilike(pattern),
            )
        for row in session.scalars(relation_query.limit(limit)):
            lexical.append(
                SearchHit(
                    kind="relation",
                    id=str(row.id),
                    title=row.label or row.relation_type,
                    detail=row.edge_key,
                    score=row.confidence,
                )
            )
        if similar_to:
            try:
                anchor = session.get(Event, uuid.UUID(similar_to))
            except ValueError:
                anchor = None
            if anchor and anchor.embedding:
                scored = []
                for event in session.scalars(select(Event).where(Event.id != anchor.id)):
                    score = cosine(anchor.embedding, event.embedding)
                    if score >= 0.55:
                        scored.append((score, event))
                scored.sort(key=lambda item: item[0], reverse=True)
                for score, event in scored[:limit]:
                    lexical.append(
                        SearchHit(
                            kind="event",
                            id=str(event.id),
                            title=event.title,
                            detail="événement similaire",
                            score=round(score, 3),
                        )
                    )
    semantic_hits: list[SearchHit] = []
    if semantic:
        try:
            chunks = get_qa_service().agent.retriever.retrieve(
                q,
                SearchFilters(
                    date_from=date_from,
                    date_to=date_to,
                    countries=[country.upper()] if country else [],
                    source_ids=[source_id] if source_id else [],
                ),
            )
        except Exception:
            chunks = []
        short = len(q.split()) <= 2
        for chunk in chunks[:limit]:
            blob = f"{chunk.title} {chunk.text}"
            if short and not mentions(q, blob):
                continue
            semantic_hits.append(
                SearchHit(
                    kind="document",
                    id=chunk.document_id,
                    title=chunk.title,
                    detail=chunk.text[:180],
                    score=round(chunk.score, 3),
                )
            )
    by_key = {f"{hit.kind}:{hit.id}": hit for hit in lexical + semantic_hits}
    order = fuse(
        [f"{hit.kind}:{hit.id}" for hit in lexical],
        [f"{hit.kind}:{hit.id}" for hit in semantic_hits],
    )
    hits = []
    for key, score in order:
        hit = by_key[key]
        hit.score = round(overlap_boost(q, hit.title, score), 4)
        hits.append(hit)
    hits.sort(key=lambda hit: hit.score or 0, reverse=True)
    return SearchOut(query=q, semantic=semantic, hits=hits[: limit * 2])


class PassageOut(BaseModel):
    chunk_id: str
    document_id: str
    title: str
    text: str
    url: str
    source_id: str
    language: str
    countries: list[str]
    published_at: datetime | None
    social: bool  # a post is never evidence


# Score of the light reranker under which passages were unrelated, read on six searches.
UNRELATED = -3.0


@router.get("/search/passages")
def search_passages(
    q: str = Query(min_length=2, max_length=300),
    language: list[str] | None = Query(None, max_length=20),
    country: list[str] | None = Query(None, max_length=20),
    include_social: bool = False,
    limit: int = Query(20, ge=1, le=50),
) -> list[PassageOut]:
    """Passages of articles, whatever their language: the index also holds the translations.
    Sources on probation are included, since nothing here is presented as established."""
    filters = SearchFilters(
        languages=language or [],
        countries=[c.upper() for c in country or []],
        include_probation=True,
        include_social=include_social,
    )
    found = get_qa_service().agent.retriever.retrieve(q, filters, limit)
    if get_settings().reranker == "light":  # the end of a short list has nothing to do with it
        found = [c for c in found if c.score > UNRELATED]
    return [
        PassageOut(
            chunk_id=c.chunk_id, document_id=c.document_id, title=c.title, text=c.text, url=c.url,
            source_id=c.source_id, language=c.language, countries=c.countries,
            published_at=c.published_at, social=c.social,
        )
        for c in found
    ]  # fmt: skip
