from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, HttpUrl
from sqlalchemy import func, select

from synoesis.agents.t0_queries import REF_DATE
from synoesis.api.schemas import DocumentOut, Page
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.jobs import enqueue_job, get_redis
from synoesis.core.models import Document
from synoesis.core.netguard import refuse_private_url

router = APIRouter(tags=["documents"])


@router.get("/documents")
def list_documents(
    source_id: str | None = None,
    country: str | None = None,
    language: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    include_suspected: bool = True,
    include_duplicates: bool = False,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Page[DocumentOut]:
    query = select(Document)
    if source_id:
        query = query.where(Document.source_id == source_id)
    if country:
        query = query.where(Document.countries.contains([country.upper()]))
    if language:
        query = query.where(Document.language == language)
    if date_from:
        query = query.where(date_from <= REF_DATE)
    if date_to:
        query = query.where(date_to >= REF_DATE)
    if not include_suspected:
        query = query.where(Document.injection_suspected.is_(False))
    if not include_duplicates:
        query = query.where(Document.duplicate_of.is_(None))
    with session_scope(readonly=True) as session:
        total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = session.scalars(query.order_by(REF_DATE.desc()).limit(limit).offset(offset))
        items = [
            DocumentOut(
                id=str(d.id),
                source_id=d.source_id,
                channel=d.channel,
                url=d.url,
                title=d.title,
                summary=(d.summary or "")[:600],
                language=d.language,
                countries=list(d.countries or []),
                event_time=d.event_time,
                published_at=d.published_at,
                collected_at=d.collected_at,
                updated_at=d.updated_at,
                injection_suspected=d.injection_suspected,
                injection_score=d.injection_score,
                origin_cluster_id=str(d.origin_cluster_id),
                wire_agency=d.wire_agency,
                epistemic_status=d.epistemic_status.value,
            )
            for d in rows
        ]
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.get("/documents/countries")
def country_counts(date_from: datetime | None = None) -> list[dict[str, Any]]:
    country = func.unnest(Document.countries).label("country")
    query = select(country, func.count().label("documents")).where(Document.duplicate_of.is_(None))
    if date_from:
        query = query.where(date_from <= REF_DATE)
    with session_scope(readonly=True) as session:
        rows = session.execute(query.group_by("country").order_by(func.count().desc())).all()
    return [{"country": c, "documents": n} for c, n in rows]


class ManualRequest(BaseModel):
    url: HttpUrl


@router.post("/manual", status_code=202)
def manual_upload(request: ManualRequest) -> dict[str, str]:
    try:
        refuse_private_url(str(request.url))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    job_id = enqueue_job(get_redis(get_settings().redis_url), "manual", {"url": str(request.url)})
    return {"job_id": job_id, "status": "queued"}
