"""Alert centre, status changes and a live SSE feed."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select

from synoesis.api.routes.stream import SSE_HEADERS, sse
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import Alert

router = APIRouter(prefix="/alerts", tags=["alerts"])
Status = Literal["new", "read", "handled", "ignored"]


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


def _out(row: Alert) -> AlertOut:
    return AlertOut.model_validate(row, from_attributes=True)


@router.get("")
def list_alerts(
    status: str | None = None,
    severity: str | None = None,
    limit: int = Query(50, ge=1, le=200),
) -> AlertPage:
    query = select(Alert).order_by(Alert.created_at.desc())
    if status:
        query = query.where(Alert.status == status)
    if severity:
        query = query.where(Alert.severity == severity)
    with session_scope(readonly=True) as session:
        total = session.scalar(select(func.count()).select_from(Alert)) or 0
        opened = (
            session.scalar(select(func.count()).select_from(Alert).where(Alert.status == "new"))
            or 0
        )
        items = [_out(r) for r in session.scalars(query.limit(limit))]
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
