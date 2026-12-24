"""Coverage of an event by group of sources, and the editable sheet of a source."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.analysis.admiralty import effective_reliability
from synoesis.analysis.coverage import CoverageOverview, CoverageReport, cached_coverage, overview
from synoesis.api.deps import get_qa_service, shared_nli
from synoesis.core.db import session_scope
from synoesis.core.models import (
    AuditLog,
    Claim,
    Contradiction,
    Document,
    Source,
    SourceProfileChange,
)
from synoesis.ingest.core.ownership import LABELS, write_field

router = APIRouter(tags=["coverage"])
_one = threading.Lock()  # the NLI comparison is heavy: one at a time


class SheetField(BaseModel):
    field: str
    value: str | None
    evidence: str | None
    actor: str | None


class SheetChange(BaseModel):
    field: str
    old_value: str | None
    new_value: str | None
    evidence: str | None
    actor: str
    at: datetime


class SourceSheet(BaseModel):
    id: str
    name: str
    language: str | None
    ownership_label: str
    fields: list[SheetField]
    reliability: str
    reliability_detail: dict[str, Any]
    documents: int
    contradicted_claims: int  # claims of this source another source contradicts
    contradictions: list[str]
    history: list[SheetChange]


class SheetEdit(BaseModel):
    field: str
    value: str | None = Field(None, max_length=300)
    evidence: str = Field(min_length=4, max_length=500, description="URL or document")


@router.get("/coverage")
def coverage_overview() -> CoverageOverview:
    with session_scope(readonly=True) as session:
        return overview(session)


@router.get("/coverage/{event_id}")
def event_coverage(event_id: uuid.UUID) -> CoverageReport:
    embed = get_qa_service().agent.retriever.embedder.embed
    with _one, session_scope() as session:
        report = cached_coverage(session, event_id, embed, shared_nli())
    if report is None:
        raise HTTPException(404, "event not found")
    return report


def _sheet(session: Session, row: Source) -> SourceSheet:
    mine = select(Claim.id).join(Document).where(Document.source_id == row.id)
    disputed = session.scalars(
        select(Claim.text)
        .where(
            Claim.id.in_(mine),
            Claim.id.in_(select(Contradiction.claim_a_id).union(select(Contradiction.claim_b_id))),
        )
        .limit(50)
    ).all()
    values = {"ownership": row.ownership, "country": row.country, "type": row.source_kind}
    fields = []
    for name in ("ownership", "owner", "funding", "type", "country"):
        entry = (row.profile or {}).get(name) or {}
        value = entry.get("value") or values.get(name)
        evidence = entry.get("evidence")
        if evidence is None and value is not None:
            evidence = "fiche du registre"
        fields.append(
            SheetField(field=name, value=value, evidence=evidence, actor=entry.get("actor"))
        )
    history = session.scalars(
        select(SourceProfileChange)
        .where(SourceProfileChange.source_id == row.id)
        .order_by(SourceProfileChange.at.desc())
        .limit(50)
    )
    return SourceSheet(
        id=row.id,
        name=row.name,
        language=row.language,
        ownership_label=LABELS[row.ownership or "unknown"],
        fields=fields,
        reliability=effective_reliability(row.reliability_grade, row.reliability),
        reliability_detail=row.reliability_detail or {},
        documents=session.scalar(
            select(func.count()).select_from(Document).where(Document.source_id == row.id)
        )
        or 0,
        contradicted_claims=len(disputed),
        contradictions=list(disputed[:5]),
        history=[SheetChange.model_validate(h, from_attributes=True) for h in history],
    )


@router.get("/sources/{source_id}/sheet")
def source_sheet(source_id: str) -> SourceSheet:
    with session_scope(readonly=True) as session:
        row = session.get(Source, source_id)
        if row is None:
            raise HTTPException(404, "unknown source")
        return _sheet(session, row)


@router.patch("/sources/{source_id}/sheet")
def edit_sheet(source_id: str, change: SheetEdit) -> SourceSheet:
    with session_scope() as session:
        row = session.get(Source, source_id, with_for_update=True)
        if row is None:
            raise HTTPException(404, "unknown source")
        try:
            write_field(session, row, change.field, change.value, change.evidence, "analyst")
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        session.add(
            AuditLog(
                actor="analyst",
                action="source.sheet",
                target=source_id,
                details=change.model_dump(),
            )
        )
        session.flush()
        return _sheet(session, row)
