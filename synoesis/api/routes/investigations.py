"""T2 investigations: create, list, detail, and a replayable SSE stream of their steps."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from synoesis.agents.flows import FIXED
from synoesis.agents.router import route
from synoesis.agents.schemas import Tier
from synoesis.agents.t2 import service
from synoesis.agents.t2.ach import AchMatrix, Assessment, CellEdit, edit
from synoesis.api.routes.stream import SSE_HEADERS, sse
from synoesis.core.db import session_scope
from synoesis.core.models import AuditLog, Investigation

router = APIRouter(prefix="/investigations", tags=["investigations"])
FINAL = ("done", "partial", "error", "interrupted")


class InvestigationRequest(BaseModel):
    question: str = Field(min_length=8, max_length=2000)
    include_probation: bool = False
    force: bool = Field(False, description="Investigate even if the router picks T0/T1")


class InvestigationCreated(BaseModel):
    id: uuid.UUID
    route: dict[str, Any]


class InvestigationSummary(BaseModel):
    id: uuid.UUID
    question: str
    status: str
    faithfulness: float | None
    partial: bool
    tokens: int
    created_at: datetime
    finished_at: datetime | None
    not_before: datetime | None = None
    queue_reason: str | None = None
    confidence_version: str | None = None
    queue_position: int | None = None  # 1: next to run


class InvestigationDetail(InvestigationSummary):
    route: dict[str, Any]
    plan: dict[str, Any] | None
    plan_sha256: str | None
    steps: list[dict[str, Any]]
    result: dict[str, Any] | None
    assessment: Assessment | None = None
    ach: AchMatrix | None = None
    error: str | None


class InvestigationPage(BaseModel):
    items: list[InvestigationSummary]
    total: int


def _load(investigation_id: uuid.UUID) -> Investigation:
    with session_scope() as session:
        row = session.get(Investigation, investigation_id)
        if row is None:
            raise HTTPException(404, "investigation not found")
        if row.status == "running" and not service.is_active(investigation_id):
            # The process that ran it stopped: the dispatcher resumes it at the next step.
            row.status, row.queue_reason = "queued", service.RESTART_REASON
            row.not_before = datetime.now(UTC)
            session.flush()
        session.expunge(row)
        return row


@router.post("", status_code=202)
def create_investigation(request: InvestigationRequest) -> InvestigationCreated:
    decision = route(request.question, include_probation=request.include_probation)
    if decision.tier == Tier.REJECTED:
        raise HTTPException(422, f"question rejected: {decision.reason}")
    if decision.tier != Tier.T2 and not request.force:
        raise HTTPException(
            409,
            f"routed to {decision.tier.value} ({decision.reason}): use /ask, or force=true",
        )
    if decision.flow not in FIXED:  # a forced question has an open plan
        decision.flow = "investigation"
    investigation_id = service.start(request.question, decision)
    return InvestigationCreated(
        id=investigation_id,
        route={"tier": decision.tier.value, "reason": decision.reason, "flow": decision.flow},
    )


@router.get("")
def list_investigations(
    limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)
) -> InvestigationPage:
    with session_scope(readonly=True) as session:
        total = session.scalar(select(func.count()).select_from(Investigation)) or 0
        rows = session.scalars(
            select(Investigation)
            .order_by(Investigation.created_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        items = []
        for row in rows:
            item = InvestigationSummary.model_validate(row, from_attributes=True)
            item.queue_position = service.queue_position(session, row)
            items.append(item)
    return InvestigationPage(items=items, total=total)


@router.get("/{investigation_id}")
def get_investigation(investigation_id: uuid.UUID) -> InvestigationDetail:
    row = _load(investigation_id)
    detail = InvestigationDetail.model_validate(row, from_attributes=True)
    with session_scope(readonly=True) as session:
        detail.queue_position = service.queue_position(session, row)
    return detail


@router.patch("/{investigation_id}/ach")
def edit_ach(investigation_id: uuid.UUID, change: CellEdit) -> AchMatrix:
    """The analyst corrects one cell. Counts and ranks are computed again, and the change is
    written in the audit log."""
    with session_scope() as session:
        row = session.get(Investigation, investigation_id, with_for_update=True)
        if row is None or not row.ach:
            raise HTTPException(404, "no hypothesis matrix for this investigation")
        try:
            matrix = edit(AchMatrix.model_validate(row.ach), change)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        row.ach = matrix.model_dump(mode="json")
        if row.assessment:
            alternatives = [h.model_dump(mode="json") for h in matrix.hypotheses]
            row.assessment = {**row.assessment, "alternatives": alternatives}
        session.add(
            AuditLog(
                actor="analyst",
                action="investigation.ach",
                target=str(investigation_id),
                details=change.model_dump(),
            )
        )
        return matrix


async def _events(
    request: Request, investigation_id: uuid.UUID, replay_delay_ms: int
) -> AsyncIterator[str]:
    sent = 0
    while True:
        row = await run_in_threadpool(_load, investigation_id)
        for step in row.steps[sent:]:
            yield sse(step["kind"], step)
            if replay_delay_ms and row.status in FINAL:
                await asyncio.sleep(replay_delay_ms / 1000)
        sent = len(row.steps)
        if row.status in FINAL:
            yield sse(
                "done",
                {
                    "status": row.status,
                    "faithfulness": row.faithfulness,
                    "result": row.result,
                    "error": row.error,
                },
            )
            return
        if await request.is_disconnected():
            return
        await asyncio.sleep(0.5)


@router.get(
    "/{investigation_id}/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def stream_investigation(
    request: Request,
    investigation_id: uuid.UUID,
    replay_delay_ms: int = Query(0, ge=0, le=2000, description="Pacing when replaying"),
) -> StreamingResponse:
    await run_in_threadpool(_load, investigation_id)  # 404 before the stream starts
    return StreamingResponse(
        _events(request, investigation_id, replay_delay_ms),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
