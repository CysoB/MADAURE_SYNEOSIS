"""Weak signals and narratives: what is new or repeated, for the analyst to judge."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.analysis import media_map
from synoesis.analysis.narratives import WARNING as POSTS_WARNING
from synoesis.analysis.weak_signals import WARNING, precision_at
from synoesis.core.db import session_scope
from synoesis.core.models import (
    AuditLog,
    Document,
    Event,
    Narrative,
    Scenario,
    Source,
    Watchlist,
    WeakSignal,
)

router = APIRouter(tags=["novelty"])
Status = Literal["new", "watch", "confirmed", "dismissed"]


class CitedDocument(BaseModel):
    id: uuid.UUID
    title: str
    url: str
    source: str
    language: str | None
    published_at: datetime | None


class CitedEvent(BaseModel):
    id: uuid.UUID
    title: str


class SignalSheet(BaseModel):
    id: uuid.UUID
    kind: str
    title: str
    description: str
    country_code: str | None
    score: float
    status: str
    note: str | None
    first_seen: datetime
    last_seen: datetime
    watchlist_id: uuid.UUID | None
    scenario_id: uuid.UUID | None
    documents: list[CitedDocument]
    events: list[CitedEvent]


class SignalList(BaseModel):
    warning: str
    counts: dict[str, int]
    precision_at_10: float | None = Field(description="Null until signals have been sorted")
    items: list[SignalSheet]


class Decision(BaseModel):
    status: Status | None = None
    note: str | None = Field(default=None, max_length=2000)
    watchlist_id: uuid.UUID | None = None
    scenario_id: uuid.UUID | None = None


class NarrativeOut(BaseModel):
    id: uuid.UUID
    title: str
    title_model: str | None
    sources: list[str]
    first_at: datetime
    last_at: datetime
    claims: int
    coordination: dict[str, Any] | None
    documents: list[CitedDocument]
    events: list[CitedEvent]


def _documents(session: Session, ids: list[uuid.UUID], limit: int = 12) -> list[CitedDocument]:
    rows = session.execute(
        select(Document, Source.name)
        .join(Source, Source.id == Document.source_id)
        .where(Document.id.in_(ids))
        .order_by(Document.published_at.desc().nulls_last())
        .limit(limit)
    ).tuples()
    return [
        CitedDocument(id=d.id, title=d.title, url=d.url, source=name, language=d.language,
                      published_at=d.published_at)
        for d, name in rows
    ]  # fmt: skip


def _events(session: Session, ids: list[uuid.UUID]) -> list[CitedEvent]:
    rows = session.scalars(select(Event).where(Event.id.in_(ids)).limit(8))
    return [CitedEvent(id=e.id, title=e.title) for e in rows]


def _sheet(session: Session, row: WeakSignal) -> SignalSheet:
    fields = ("id", "kind", "title", "description", "country_code", "score", "status", "note",
              "first_seen", "last_seen", "watchlist_id", "scenario_id")  # fmt: skip
    return SignalSheet(
        **{f: getattr(row, f) for f in fields},
        documents=_documents(session, row.document_ids),
        events=_events(session, row.event_ids),
    )


@router.get("/weak-signals")
def list_weak_signals(
    status: Status | None = None, kind: str | None = None, limit: int = Query(50, ge=1, le=200)
) -> SignalList:
    query = select(WeakSignal).order_by(WeakSignal.score.desc(), WeakSignal.last_seen.desc())
    if status:
        query = query.where(WeakSignal.status == status)
    if kind:
        query = query.where(WeakSignal.kind == kind)
    with session_scope(readonly=True) as session:
        counts = session.execute(
            select(WeakSignal.status, func.count()).group_by(WeakSignal.status)
        ).tuples()
        return SignalList(
            warning=WARNING,
            counts=dict(counts.all()),
            precision_at_10=precision_at(session.scalars(select(WeakSignal)).all(), 10),
            items=[_sheet(session, row) for row in session.scalars(query.limit(limit))],
        )


@router.patch("/weak-signals/{signal_id}")
def sort_weak_signal(signal_id: uuid.UUID, body: Decision) -> SignalSheet:
    """The analyst's word. A signal has no other way to be confirmed or dismissed."""
    changes = body.model_dump(exclude_unset=True)
    with session_scope() as session:
        row = session.get(WeakSignal, signal_id, with_for_update=True)
        if row is None:
            raise HTTPException(404, "unknown signal")
        for field, model in (("watchlist_id", Watchlist), ("scenario_id", Scenario)):
            if changes.get(field) and session.get(model, changes[field]) is None:
                raise HTTPException(404, f"unknown {field.removesuffix('_id')}")
        if changes.get("status", "") is None:
            changes.pop("status")
        before = {k: str(getattr(row, k)) for k in changes}
        for name, value in changes.items():
            setattr(row, name, value)
        if "status" in changes:
            row.decided_at = datetime.now(UTC)
        session.add(
            AuditLog(actor="analyst", action="weak_signal.sort", target=str(signal_id),
                     details={"from": before, "to": {k: str(v) for k, v in changes.items()}})
        )  # fmt: skip
        session.flush()
        return _sheet(session, row)


@router.get("/narratives")
def list_narratives(
    event_id: uuid.UUID | None = None,
    coordinated: bool | None = None,
    limit: int = Query(30, ge=1, le=100),
) -> list[NarrativeOut]:
    query = select(Narrative).order_by(
        func.jsonb_array_length(Narrative.sources).desc(), Narrative.last_at.desc()
    )
    if event_id:
        query = query.where(Narrative.event_ids.contains([event_id]))
    if coordinated is not None:
        blank = Narrative.key.like("n:%")
        query = query.where(~blank if coordinated else blank)
    with session_scope(readonly=True) as session:
        return [
            NarrativeOut(
                id=n.id,
                title=n.title,
                title_model=n.title_model,
                sources=n.sources,
                first_at=n.first_at,
                last_at=n.last_at,
                claims=len(n.claim_ids),
                coordination={**n.coordination, "warning": POSTS_WARNING}
                if n.coordination
                else None,
                documents=_documents(session, n.document_ids, 8),
                events=_events(session, n.event_ids),
            )
            for n in session.scalars(query.limit(limit))
        ]


class SourceTone(BaseModel):
    tone: float
    documents: int


class SourceProfile(BaseModel):
    id: str
    name: str
    country: str | None
    language: str | None
    ownership: str | None
    documents: int
    categories: dict[str, int]
    frames: dict[str, int]
    tones: dict[str, SourceTone]
    x: float | None = Field(description="Null when the source was not read enough")
    y: float | None


class ComparedGroup(BaseModel):
    name: str
    sources: list[str]
    documents: int
    categories: dict[str, int]
    frames: dict[str, int]


class GroupComparison(BaseModel):
    key: str
    label: str
    groups: list[ComparedGroup]


class MediaMap(BaseModel):
    computed_at: datetime | None
    note: str
    documents: int
    minimum_documents: int
    minimum_sources: int
    explained: list[float] | None = Field(description="Null when too few sources for a map")
    frames: dict[str, str]
    sources: list[SourceProfile]
    comparisons: list[GroupComparison]


class FramingDay(BaseModel):
    day: str
    statements: int
    sources: int
    frames: dict[str, int]


class EventFraming(BaseModel):
    frames: dict[str, str]
    days: list[FramingDay]


@router.get("/media/map")
def get_media_map() -> MediaMap:
    with session_scope(readonly=True) as session:
        report = media_map.load(session) or {"computed_at": None, "documents": 0, "explained": None,
                                             "sources": [], "comparisons": []}  # fmt: skip
    return MediaMap(
        **{
            k: report[k]
            for k in ("computed_at", "documents", "explained", "sources", "comparisons")
        },
        note=media_map.NOTE,
        frames={k: label for k, (label, _) in media_map.FRAMES.items()},
        minimum_documents=media_map.MIN_DOCUMENTS,
        minimum_sources=media_map.MIN_SOURCES,
    )


@router.get("/media/framing/{event_id}")
def event_framing(event_id: uuid.UUID) -> EventFraming:
    """How the angle of the statements about one event changes, day by day."""
    with session_scope(readonly=True) as session:
        report = media_map.load(session)
        days = media_map.framing_by_day(session, event_id, report) if report else []
    return EventFraming(frames={k: label for k, (label, _) in media_map.FRAMES.items()}, days=days)
