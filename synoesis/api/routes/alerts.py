"""Alert centre, status changes and a live SSE feed."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select

from synoesis.alerts.severity import confidence_of, severity_of, urgency_of
from synoesis.api.routes.stream import SSE_HEADERS, sse
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import Alert, Entity, Event

router = APIRouter(prefix="/alerts", tags=["alerts"])
Status = Literal["new", "read", "handled", "ignored", "archived"]


class AlertOut(BaseModel):
    id: uuid.UUID
    watchlist_id: uuid.UUID | None
    rule: str
    severity: str
    title: str
    body: str
    payload: dict[str, Any]
    status: str
    occurrences: int
    notified_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AlertPage(BaseModel):
    items: list[AlertOut]
    total: int
    open: int
    ntfy_configured: bool


class AlertStatusIn(BaseModel):
    status: Status


def _out(row: Alert, event: Event | None = None, entities: list[str] | None = None) -> AlertOut:
    payload = dict(row.payload or {})
    severity = row.severity
    if event is not None:
        severity = severity_of(
            category=event.category,
            confirmation=event.confirmation_level,
            origins=event.independent_origins or 0,
            contradictions=event.contradiction_count or 0,
        )
        payload.update(
            {
                "event_id": str(event.id),
                "country": event.country_code,
                "category": event.category,
                "summary": event.description or event.title,
                "event_time": event.time_from.isoformat() if event.time_from else None,
                "published_at": event.first_reported_at.isoformat()
                if event.first_reported_at
                else None,
                "collected_at": event.created_at.isoformat() if event.created_at else None,
                "independent_origins": event.independent_origins,
                "confirmation": event.confirmation_level,
                "confidence": confidence_of(
                    event.confirmation_level, event.independent_origins or 0
                ),
                "urgency": urgency_of(event.last_reported_at or event.first_reported_at),
                "entities": entities or [],
                "reason": payload.get("reason")
                or "Alerte reliée à un événement déjà collecté. La gravité vient de la "
                "catégorie, de la confirmation et des origines, pas du vocabulaire.",
                "rule_severity": row.severity,
            }
        )
    data = AlertOut.model_validate(row, from_attributes=True)
    return data.model_copy(update={"severity": severity, "payload": payload})


@router.get("")
def list_alerts(
    status: str | None = None,
    severity: str | None = None,
    country: str | None = None,
    category: str | None = None,
    sort: str = "date",
    limit: int = Query(50, ge=1, le=200),
) -> AlertPage:
    query = select(Alert).order_by(Alert.created_at.desc())
    if status:
        query = query.where(Alert.status == status)
    else:
        query = query.where(Alert.status != "archived")
    with session_scope(readonly=True) as session:
        total = session.scalar(select(func.count()).select_from(Alert)) or 0
        opened = (
            session.scalar(select(func.count()).select_from(Alert).where(Alert.status == "new"))
            or 0
        )
        rows = list(session.scalars(query.limit(limit * 2)))
        event_ids = []
        for row in rows:
            raw = (row.payload or {}).get("event_id")
            if isinstance(raw, str):
                with contextlib.suppress(ValueError):
                    event_ids.append(uuid.UUID(raw))
        events = {
            item.id: item
            for item in session.scalars(
                select(Event).where(Event.id.in_(event_ids or [uuid.uuid4()]))
            )
        }
        entity_ids = {node for item in events.values() for node in (item.entity_ids or [])}
        names = {
            item.id: item.name
            for item in session.scalars(
                select(Entity).where(Entity.id.in_(entity_ids or {uuid.uuid4()}))
            )
        }
        items = []
        for row in rows:
            raw = (row.payload or {}).get("event_id")
            event = None
            if isinstance(raw, str):
                try:
                    event = events.get(uuid.UUID(raw))
                except ValueError:
                    event = None
            labels = [names.get(node, "") for node in (event.entity_ids or [])] if event else []
            item = _out(row, event, [name for name in labels if name])
            if severity and item.severity != severity:
                continue
            if country and (item.payload or {}).get("country") != country.upper():
                continue
            if category and (item.payload or {}).get("category") != category:
                continue
            items.append(item)
        rank = {"critical": 0, "high": 1, "moderate": 2, "warning": 2, "low": 3, "info": 4}
        if sort == "severity":
            items.sort(
                key=lambda item: (rank.get(item.severity, 9), item.created_at), reverse=False
            )
        items = items[:limit]
    topic = get_settings().ntfy_topic.get_secret_value()
    return AlertPage(items=items, total=total, open=opened, ntfy_configured=bool(topic))


@router.patch("/{alert_id}")
def update_alert(alert_id: uuid.UUID, body: AlertStatusIn) -> AlertOut:
    with session_scope() as session:
        row = session.get(Alert, alert_id)
        if row is None:
            raise HTTPException(404, "alert not found")
        row.status = body.status
        session.flush()
        session.refresh(row)
        return _out(row)


def _latest(after: datetime | None) -> list[Alert]:
    query = select(Alert).order_by(Alert.created_at.asc())
    if after is not None:
        query = query.where(Alert.created_at > after)
    with session_scope(readonly=True) as session:
        rows = list(session.scalars(query.limit(50)))
        for row in rows:
            session.expunge(row)
        return rows


async def _events(request: Request) -> AsyncIterator[str]:
    cursor: datetime | None = None
    while True:
        rows = await run_in_threadpool(_latest, cursor)
        for row in rows:
            yield sse("alert", _out(row).model_dump(mode="json"))
            cursor = row.created_at
        if await request.is_disconnected():
            return
        await asyncio.sleep(2)


@router.get("/stream", response_class=StreamingResponse)
async def stream_alerts(request: Request) -> StreamingResponse:
    return StreamingResponse(_events(request), media_type="text/event-stream", headers=SSE_HEADERS)
