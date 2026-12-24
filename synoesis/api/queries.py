"""Shared read queries for events and entities (filters, coordinates, conversions)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import HTTPException, Query
from sqlalchemy import ColumnElement, Select, func, or_, select

from synoesis.api.schemas import EntityOut, EventOut
from synoesis.core.models import Claim, Document, Entity, Event

DateField = Literal["event", "published"]

EVENT_LAT = func.ST_Y(func.ST_Centroid(Event.geom))
EVENT_LON = func.ST_X(func.ST_Centroid(Event.geom))
ENTITY_LAT = func.ST_Y(Entity.geom)
ENTITY_LON = func.ST_X(Entity.geom)


def event_ref_date(date_field: DateField) -> ColumnElement[datetime]:
    """Reference date of an event: real-world time (falling back to first report) or first
    publication. The analyst chooses which one drives filters and the timeline."""
    if date_field == "published":
        return func.coalesce(Event.first_reported_at, Event.created_at)
    return func.coalesce(Event.time_from, Event.first_reported_at, Event.created_at)


def parse_bbox(bbox: str | None) -> tuple[float, float, float, float] | None:
    if not bbox:
        return None
    try:
        west, south, east, north = (float(v) for v in bbox.split(","))
    except ValueError as exc:
        raise HTTPException(422, "bbox must be 'west,south,east,north'") from exc
    return west, south, east, north


class EventFilters:
    """Query parameters shared by /events, /map/* and /timeline/histogram."""

    def __init__(
        self,
        bbox: str | None = Query(None, description="west,south,east,north (WGS84)"),
        country: list[str] | None = Query(None),
        category: list[str] | None = Query(None),
        confirmation_level: list[str] | None = Query(None),
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        date_field: DateField = "event",
        q: str | None = Query(None, max_length=200),
        source_id: str | None = Query(None),
        tone: str | None = Query(None),
    ) -> None:
        self.bbox = bbox
        self.country = country or []
        self.category = category or []
        self.confirmation_level = confirmation_level or []
        self.date_from = date_from
        self.date_to = date_to
        self.date_field: DateField = date_field
        self.q = q
        self.source_id = source_id
        self.tone = tone

    def apply(self, query: Select[Any]) -> Select[Any]:
        ref = event_ref_date(self.date_field)
        box = parse_bbox(self.bbox)
        if box:
            query = query.where(func.ST_Intersects(Event.geom, func.ST_MakeEnvelope(*box, 4326)))
        if self.country:
            query = query.where(Event.country_code.in_([c.upper() for c in self.country]))
        if self.category:
            query = query.where(Event.category.in_(self.category))
        if self.confirmation_level:
            query = query.where(Event.confirmation_level.in_(self.confirmation_level))
        if self.date_from:
            query = query.where(ref >= self.date_from)
        if self.date_to:
            query = query.where(ref <= self.date_to)
        if self.source_id:
            linked = (
                select(Claim.event_id)
                .join(Document, Document.id == Claim.document_id)
                .where(Document.source_id == self.source_id, Claim.event_id.is_not(None))
            )
            query = query.where(Event.id.in_(linked))
        if self.tone:
            query = query.where(Event.tone == self.tone)
        if self.q:
            pattern = f"%{self.q}%"
            query = query.where(or_(Event.title.ilike(pattern), Event.description.ilike(pattern)))
        return query


def event_out(ev: Event, lat: float | None, lon: float | None) -> EventOut:
    return EventOut(
        id=str(ev.id),
        title=ev.title,
        description=ev.description,
        category=ev.category,
        lexical_category=ev.lexical_category,
        llm_category=ev.llm_category,
        category_status=ev.category_status,
        category_confidence=ev.category_confidence,
        category_model=ev.category_model,
        category_version=ev.category_version,
        plover_type=ev.plover_type,
        acled_type=ev.acled_type,
        place_name=ev.place_name,
        country_code=ev.country_code,
        precision=ev.precision,
        lat=lat,
        lon=lon,
        event_time=ev.time_from,
        event_time_to=ev.time_to,
        first_reported_at=ev.first_reported_at,
        last_reported_at=ev.last_reported_at,
        created_at=ev.created_at,
        updated_at=ev.updated_at,
        epistemic_status=ev.epistemic_status.value,
        confirmation_level=ev.confirmation_level,
        independent_origins=ev.independent_origins,
        publishers_count=ev.publishers_count,
        contradiction_count=ev.contradiction_count,
    )


def entity_out(e: Entity, lat: float | None, lon: float | None) -> EntityOut:
    return EntityOut(
        id=str(e.id),
        name=e.name,
        type=e.entity_type,
        qid=e.wikidata_qid,
        description=e.description,
        aliases=list(e.aliases or []),
        country_code=e.country_code,
        lat=lat,
        lon=lon,
        mention_count=e.mention_count,
        first_seen=e.first_seen,
        last_seen=e.last_seen,
    )
