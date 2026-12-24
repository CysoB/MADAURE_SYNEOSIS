from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from synoesis.agents.schemas import ClaimRating
from synoesis.analysis.admiralty import confidence, effective_reliability
from synoesis.analysis.classifier import decide
from synoesis.analysis.taxonomy import Category
from synoesis.api.queries import EVENT_LAT, EVENT_LON, EventFilters, event_out, event_ref_date
from synoesis.api.schemas import (
    ClaimOut,
    ContradictionOut,
    DocumentRef,
    EntityRef,
    EventDetail,
    EventOut,
    EventUpdateOut,
    OriginGroup,
    Page,
)
from synoesis.core.db import session_scope
from synoesis.core.models import Claim, Contradiction, Document, Entity, Event, EventUpdate, Source

router = APIRouter(tags=["events"])


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise HTTPException(404, "unknown id") from exc


def _rating(claim: Claim, source: Source, event: Event) -> ClaimRating:
    """The source's letter and the claim's figure, side by side and never combined."""
    letter = effective_reliability(source.reliability_grade, source.reliability)
    trust = confidence(event.independent_origins or 0, letter, event.contradiction_count or 0)
    return ClaimRating(
        source_reliability=letter,
        credibility=claim.credibility or 6,
        credibility_reason=claim.credibility_reason or "pas encore évaluée",
        confidence=trust.level,
        confidence_reason=trust.reason,
    )


@router.get("/events")
def list_events(
    filters: Annotated[EventFilters, Depends()],
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Page[EventOut]:
    base = filters.apply(select(Event.id))
    query = filters.apply(select(Event, EVENT_LAT, EVENT_LON))
    query = query.order_by(event_ref_date(filters.date_field).desc(), Event.id)
    with session_scope(readonly=True) as session:
        total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = session.execute(query.limit(limit).offset(offset)).all()
        items = [event_out(ev, lat, lon) for ev, lat, lon in rows]
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.get("/events/{event_id}")
def get_event(event_id: str) -> EventDetail:
    key = _uuid(event_id)
    with session_scope(readonly=True) as session:
        row = session.execute(
            select(Event, EVENT_LAT, EVENT_LON).where(Event.id == key)
        ).one_or_none()
        if row is None:
            raise HTTPException(404, "unknown event")
        ev, lat, lon = row
        claim_rows = session.execute(
            select(Claim, Document, Source)
            .join(Document, Document.id == Claim.document_id)
            .join(Source, Source.id == Document.source_id)
            .where(Claim.event_id == key)
            .order_by(Document.published_at.asc().nulls_last())
        ).all()
        groups: dict[str, OriginGroup] = {}
        seen_docs: set[uuid.UUID] = set()
        claims: list[ClaimOut] = []
        for claim, doc, source in claim_rows:
            claims.append(
                ClaimOut(
                    id=str(claim.id),
                    text=claim.text,
                    quote=claim.quote,
                    subject=claim.subject,
                    predicate=claim.predicate,
                    object=claim.object,
                    epistemic_status=claim.epistemic_status.value,
                    tainted=claim.tainted,
                    document_id=str(doc.id),
                    chunk_id=str(claim.chunk_id) if claim.chunk_id else None,
                    source_id=doc.source_id,
                    url=doc.url,
                    published_at=doc.published_at,
                    language=claim.language or doc.language,
                    rating=_rating(claim, source, row[0]),
                )
            )
            if doc.id in seen_docs:
                continue
            seen_docs.add(doc.id)
            origin = str(doc.origin_cluster_id)
            groups.setdefault(origin, OriginGroup(origin_cluster_id=origin, documents=[]))
            groups[origin].documents.append(
                DocumentRef(
                    id=str(doc.id),
                    title=doc.title,
                    url=doc.url,
                    source_id=doc.source_id,
                    source_name=source.name,
                    reliability=source.reliability,
                    language=doc.language,
                    published_at=doc.published_at,
                    collected_at=doc.collected_at,
                    wire_agency=doc.wire_agency,
                )
            )
        texts = {c.id: c.text for c in claims}
        contradictions = [
            ContradictionOut(
                claim_a_id=str(c.claim_a_id),
                claim_b_id=str(c.claim_b_id),
                text_a=texts.get(str(c.claim_a_id), ""),
                text_b=texts.get(str(c.claim_b_id), ""),
                score=c.score,
            )
            for c in session.scalars(select(Contradiction).where(Contradiction.event_id == key))
        ]
        entities = [
            EntityRef(id=str(e.id), name=e.name, type=e.entity_type, qid=e.wikidata_qid)
            for e in session.scalars(
                select(Entity)
                .where(Entity.id.in_(ev.entity_ids or []))
                .order_by(Entity.mention_count.desc())
            )
        ]
        history = [
            EventUpdateOut(at=u.at, kind=u.kind, detail=u.detail)
            for u in session.scalars(
                select(EventUpdate).where(EventUpdate.event_id == key).order_by(EventUpdate.at)
            )
        ]
        return EventDetail(
            **event_out(ev, lat, lon).model_dump(),
            sources=sorted(groups.values(), key=lambda g: -len(g.documents)),
            claims=claims,
            contradictions=contradictions,
            entities=entities,
            history=history,
        )


class CategoryDecision(BaseModel):
    category: Category | None = None  # None validates the current one


@router.post("/events/{event_id}/category")
def decide_category(event_id: str, decision: CategoryDecision) -> EventOut:
    """Analyst's decision: final for this event, and one more example for the classifier."""
    key = _uuid(event_id)
    with session_scope() as session:
        event = session.get(Event, key)
        if event is None:
            raise HTTPException(404, "unknown event")
        decide(session, event, decision.category or event.category)
        session.flush()
        ev, lat, lon = session.execute(
            select(Event, EVENT_LAT, EVENT_LON).where(Event.id == key)
        ).one()
        return event_out(ev, lat, lon)
