"""Watchlist CRUD."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from synoesis.briefs.living import LivingBrief
from synoesis.core.db import session_scope
from synoesis.core.models import Watchlist, WatchlistBrief

router = APIRouter(prefix="/watchlists", tags=["watchlists"])


class WatchlistIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str = ""
    entity_ids: list[str] = Field(default_factory=list)
    countries: list[str] = Field(default_factory=list)
    bbox: list[float] | None = None
    polygon: dict[str, Any] | None = None
    zones: list[dict[str, Any]] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    signal_types: list[str] = Field(default_factory=list)
    thresholds: dict[str, Any] = Field(default_factory=dict)
    rules: list[dict[str, Any]] = Field(default_factory=list)
    enabled: bool = True


class BriefVersion(BaseModel):
    version: int
    generated_at: datetime
    model: str | None
    facts: int


class WatchlistOut(WatchlistIn):
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime


@router.get("")
def list_watchlists() -> list[WatchlistOut]:
    with session_scope(readonly=True) as session:
        rows = session.scalars(select(Watchlist).order_by(Watchlist.name)).all()
        return [WatchlistOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("", status_code=201)
def create_watchlist(body: WatchlistIn) -> WatchlistOut:
    with session_scope() as session:
        row = Watchlist(**body.model_dump())
        session.add(row)
        session.flush()
        session.refresh(row)
        return WatchlistOut.model_validate(row, from_attributes=True)


@router.get("/{watchlist_id}/matches")
def watchlist_matches(watchlist_id: uuid.UUID, limit: int = 30) -> list[dict]:
    from synoesis.alerts.engine import matches_watchlist
    from synoesis.alerts.runner import _event_point
    from synoesis.core.models import Event

    with session_scope(readonly=True) as session:
        row = session.get(Watchlist, watchlist_id)
        if row is None:
            raise HTTPException(404, "watchlist not found")
        events = list(session.scalars(select(Event).order_by(Event.time_from.desc()).limit(200)))
        matched = []
        for event in events:
            lon, lat = _event_point(event)
            if matches_watchlist(
                row,
                country=event.country_code,
                category=event.category,
                title=event.title,
                lon=lon,
                lat=lat,
                entity_ids=[str(item) for item in (event.entity_ids or [])],
                confidence=event.confidence,
            ):
                matched.append(
                    {
                        "id": str(event.id),
                        "title": event.title,
                        "category": event.category,
                        "country_code": event.country_code,
                        "time": event.time_from.isoformat() if event.time_from else None,
                    }
                )
            if len(matched) >= limit:
                break
        return matched


@router.get("/{watchlist_id}/briefs")
def brief_versions(watchlist_id: uuid.UUID) -> list[BriefVersion]:
    with session_scope(readonly=True) as session:
        rows = session.scalars(
            select(WatchlistBrief)
            .where(WatchlistBrief.watchlist_id == watchlist_id)
            .order_by(WatchlistBrief.version.desc())
            .limit(100)
        )
        return [
            BriefVersion(
                version=r.version,
                generated_at=r.generated_at,
                model=r.model,
                facts=len(r.payload.get("facts") or []),
            )
            for r in rows
        ]


@router.get("/{watchlist_id}/brief")
def living_brief(watchlist_id: uuid.UUID, version: int | None = None) -> LivingBrief:
    """Stored version (the newest by default). Reading it never calls the model."""
    query = select(WatchlistBrief).where(WatchlistBrief.watchlist_id == watchlist_id)
    if version is not None:
        query = query.where(WatchlistBrief.version == version)
    with session_scope(readonly=True) as session:
        row = session.scalar(query.order_by(WatchlistBrief.version.desc()).limit(1))
        if row is None:
            raise HTTPException(404, "no brief yet for this watchlist")
        return LivingBrief.model_validate(row.payload)


@router.get("/{watchlist_id}")
def get_watchlist(watchlist_id: uuid.UUID) -> WatchlistOut:
    with session_scope(readonly=True) as session:
        row = session.get(Watchlist, watchlist_id)
        if row is None:
            raise HTTPException(404, "watchlist not found")
        return WatchlistOut.model_validate(row, from_attributes=True)


@router.patch("/{watchlist_id}")
def update_watchlist(watchlist_id: uuid.UUID, body: WatchlistIn) -> WatchlistOut:
    with session_scope() as session:
        row = session.get(Watchlist, watchlist_id)
        if row is None:
            raise HTTPException(404, "watchlist not found")
        for key, value in body.model_dump().items():
            setattr(row, key, value)
        session.flush()
        session.refresh(row)
        return WatchlistOut.model_validate(row, from_attributes=True)


@router.delete("/{watchlist_id}", status_code=204)
def delete_watchlist(watchlist_id: uuid.UUID) -> None:
    with session_scope() as session:
        row = session.get(Watchlist, watchlist_id)
        if row is None:
            raise HTTPException(404, "watchlist not found")
        session.delete(row)
