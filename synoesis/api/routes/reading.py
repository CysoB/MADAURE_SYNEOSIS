"""Read-time inferences over claims: tone, stance, factions, and translation beside the original."""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm.attributes import flag_modified

from synoesis.analysis.reading import stance_of, tone_of
from synoesis.analysis.translate import ensure_translation
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import Claim, Document, Entity, Event, FactionHypothesis, Relation, Source
from synoesis.llm.budgets import Budget, BudgetExceeded
from synoesis.llm.provider import LLMError, build_provider
from synoesis.llm.usage import sql_recorder

router = APIRouter(tags=["reading"])
CORPUS_START = datetime(2026, 9, 1, tzinfo=UTC)


class ToneRow(BaseModel):
    source_id: str
    source_name: str
    language: str | None
    tone: str
    score: float
    claims: int


class LinkedEvent(BaseModel):
    event_id: str
    title: str
    category: str
    weight: float


class MediaComparison(BaseModel):
    note: str = (
        "Le ton décrit le texte cité. Il ne désigne pas l'orientation politique du média "
        "ni une intention."
    )
    shared_entities: list[str] = []
    divergent_tones: bool = False
    arguments: list[str] = []


class ReadingOut(BaseModel):
    epistemic_status: str = "inference"
    method: str = "lexical"
    tones: list[ToneRow]
    cross_category: list[LinkedEvent]
    comparison: MediaComparison = MediaComparison()


class StanceEdge(BaseModel):
    other_id: str
    other_name: str
    stance: str
    confidence: float
    claim_id: str
    valid_from: datetime | None
    quote: str


class FactionMember(BaseModel):
    id: str
    name: str


class FactionGroup(BaseModel):
    stance: str
    kind: str = "coalition"
    members: list[FactionMember]
    central: list[str] = []
    claim_ids: list[str]
    event_ids: list[str] = []
    cohesion: float = 0.0
    confidence: float
    valid_from: datetime | None = None
    method: str = "recurrent-stance"
    detail: dict = {}


class FactionsOut(BaseModel):
    epistemic_status: str = "hypothesis"
    method: str = (
        "Paires vues dans au moins deux documents, avec un indice de posture explicite. "
        "Une seule dépêche ne crée pas de groupe. Hypothèse, pas une alliance attestée."
    )
    groups: list[FactionGroup]


class TranslationOut(BaseModel):
    language: str
    title: str
    summary: str
    original_title: str
    original_language: str | None
    translated: bool


class _Rendered(BaseModel):
    title: str = Field(max_length=400)
    summary: str = Field(max_length=1200)


def _key(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise HTTPException(404, "unknown id") from exc


@router.get("/events/{event_id}/reading")
def event_reading(event_id: str) -> ReadingOut:
    key = _key(event_id)
    with session_scope(readonly=True) as session:
        event = session.get(Event, key)
        if event is None:
            raise HTTPException(404, "unknown event")
        rows = session.execute(
            select(Claim.text, Document.language, Source.id, Source.name)
            .join(Document, Document.id == Claim.document_id)
            .join(Source, Source.id == Document.source_id)
            .where(Claim.event_id == key)
        ).all()
        other = aliased_events(session, event)
        shared = []
        if event.entity_ids:
            shared = [
                row.name
                for row in session.scalars(select(Entity).where(Entity.id.in_(event.entity_ids)))
            ]
    buckets: dict[str, list] = defaultdict(list)
    names: dict[str, tuple[str, str | None]] = {}
    for text, language, source_id, source_name in rows:
        buckets[source_id].append(text or "")
        names[source_id] = (source_name, language)
    tones = []
    for source_id, texts in buckets.items():
        scored = tone_of(" ".join(texts))
        name, language = names[source_id]
        tones.append(
            ToneRow(
                source_id=source_id,
                source_name=name,
                language=language,
                tone=scored.label,
                score=round(scored.score, 3),
                claims=len(texts),
            )
        )
    tones.sort(key=lambda row: row.source_name)
    arguments = []
    for text, _language, _source_id, source_name in rows:
        for sentence in re.split(r"(?<=[.!?])\s+", text or ""):
            if re.search(r"\b(affirme|selon|dénonce|claims|said|declared|a déclaré)\b", sentence, re.I):
                arguments.append(f"{source_name}: {sentence.strip()[:220]}")
            if len(arguments) >= 6:
                break
    return ReadingOut(
        tones=tones,
        cross_category=other,
        comparison=MediaComparison(
            shared_entities=sorted(shared),
            divergent_tones=len({row.tone for row in tones}) > 1,
            arguments=arguments,
        ),
    )


def aliased_events(session, event: Event) -> list[LinkedEvent]:
    src = select(
        Relation.dst_event_id.label("other"),
        Relation.weight,
    ).where(
        Relation.relation_type == "related_event",
        Relation.recorded_to.is_(None),
        Relation.src_event_id == event.id,
    )
    dst = select(
        Relation.src_event_id.label("other"),
        Relation.weight,
    ).where(
        Relation.relation_type == "related_event",
        Relation.recorded_to.is_(None),
        Relation.dst_event_id == event.id,
    )
    linked = src.union_all(dst).subquery()
    rows = session.execute(
        select(Event.id, Event.title, Event.category, linked.c.weight)
        .join(linked, linked.c.other == Event.id)
        .where(Event.category != event.category)
        .order_by(linked.c.weight.desc())
        .limit(8)
    ).all()
    return [
        LinkedEvent(event_id=str(eid), title=title, category=category, weight=weight)
        for eid, title, category, weight in rows
    ]


@router.get("/entities/{entity_id}/stances")
def entity_stances(entity_id: str, limit: int = Query(40, ge=1, le=100)) -> list[StanceEdge]:
    key = _key(entity_id)
    with session_scope(readonly=True) as session:
        if session.get(Entity, key) is None:
            raise HTTPException(404, "unknown entity")
        claims = session.scalars(
            select(Claim)
            .where(Claim.entity_ids.contains([key]), func.cardinality(Claim.entity_ids) >= 2)
            .order_by(Claim.extracted_at.desc())
            .limit(400)
        ).all()
        hits: list[tuple[Claim, uuid.UUID, str, float]] = []
        wanted: set[uuid.UUID] = set()
        seen: set[tuple[uuid.UUID, str]] = set()
        for claim in claims:
            found = stance_of(f"{claim.text} {claim.quote or ''}")
            if found is None:
                continue
            for other in claim.entity_ids:
                marker = (other, found.stance)
                if other == key or marker in seen:
                    continue
                seen.add(marker)
                hits.append((claim, other, found.stance, found.confidence))
                wanted.add(other)
            if len(hits) >= limit:
                break
        names = {
            row.id: row.name
            for row in session.scalars(select(Entity).where(Entity.id.in_(wanted or {key})))
        }
    return [
        StanceEdge(
            other_id=str(other),
            other_name=names.get(other, str(other)),
            stance=stance,
            confidence=confidence,
            claim_id=str(claim.id),
            valid_from=claim.time_from,
            quote=(claim.quote or claim.text)[:240],
        )
        for claim, other, stance, confidence in hits[:limit]
    ]


@router.get("/factions")
def factions(limit: int = Query(8, ge=1, le=20)) -> FactionsOut:
    with session_scope(readonly=True) as session:
        rows = session.scalars(
            select(FactionHypothesis)
            .where(FactionHypothesis.recorded_to.is_(None))
            .order_by(FactionHypothesis.confidence.desc(), FactionHypothesis.cohesion.desc())
            .limit(limit)
        ).all()
        name_ids = {node for row in rows for node in (row.member_ids or [])}
        labels = {
            row.id: row.name
            for row in session.scalars(select(Entity).where(Entity.id.in_(name_ids or {uuid.uuid4()})))
        }
    return FactionsOut(
        groups=[
            FactionGroup(
                stance=row.label,
                kind=row.kind,
                members=[
                    FactionMember(id=str(node), name=labels.get(node, str(node)))
                    for node in row.member_ids
                ],
                central=[labels.get(node, str(node)) for node in row.central_ids],
                claim_ids=[str(item) for item in row.claim_ids[:12]],
                event_ids=[str(item) for item in row.event_ids[:8]],
                cohesion=row.cohesion,
                confidence=row.confidence,
                valid_from=row.valid_from,
                method=row.method,
                detail=row.detail or {},
            )
            for row in rows
        ]
    )


@router.post("/documents/{document_id}/translate")
def translate_document(document_id: str, lang: str = Query("fr", pattern="^(fr|en)$")) -> TranslationOut:
    key = _key(document_id)
    with session_scope() as session:
        doc = session.get(Document, key)
        if doc is None:
            raise HTTPException(404, "unknown document")
        try:
            rendered = ensure_translation(session, doc, get_settings(), lang)
        except (LLMError, BudgetExceeded) as exc:
            raise HTTPException(503, "translation unavailable") from exc
        return TranslationOut(
            language=lang,
            title=rendered["title"],
            summary=rendered["summary"],
            original_title=doc.title,
            original_language=doc.language,
            translated=bool(rendered["translated"]),
        )
