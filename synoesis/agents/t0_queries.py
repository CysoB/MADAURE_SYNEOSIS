"""T0: parameterized SQL, no LLM. Runs on the read-only database role."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Date, cast, func, literal_column, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import ColumnElement

from synoesis.agents.router import Route
from synoesis.agents.schemas import QAResponse, Tier
from synoesis.core.models import Document, Source
from synoesis.ingest.core.models import SourceStatus
from synoesis.retrieval.hybrid_search import SearchFilters

REF_DATE = func.coalesce(Document.published_at, Document.event_time, Document.collected_at)


def _conditions(filters: SearchFilters) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [Document.duplicate_of.is_(None)]
    if filters.date_from:
        conditions.append(filters.date_from <= REF_DATE)
    if filters.date_to:
        conditions.append(filters.date_to >= REF_DATE)
    if filters.countries:
        conditions.append(Document.countries.overlap(filters.countries))
    if filters.languages:
        conditions.append(Document.language.in_(filters.languages))
    if filters.source_ids:
        conditions.append(Document.source_id.in_(filters.source_ids))
    return conditions


def count_documents(
    session: Session, filters: SearchFilters, group_by: str | None
) -> dict[str, Any]:
    conditions = _conditions(filters)
    total, origins = session.execute(
        select(func.count(), func.count(func.distinct(Document.origin_cluster_id))).where(
            *conditions
        )
    ).one()
    key: Any = {
        "source": Document.source_id,
        "language": Document.language,
        "day": cast(REF_DATE, Date),
        "country": func.unnest(Document.countries),
        None: Document.source_id,
    }[group_by]
    label = key.label("key")
    rows = session.execute(
        select(label, func.count().label("documents"))
        .where(*conditions)
        .group_by(literal_column("key"))
        .order_by(func.count().desc())
        .limit(50)
    ).all()
    return {
        "total": total,
        "origins": origins,
        "rows": [{"key": str(k), "documents": n} for k, n in rows],
    }


def list_sources(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        select(
            Source.id,
            Source.name,
            Source.kind,
            Source.status,
            Source.reliability,
            Source.language,
            Source.last_success_at,
        )
        .where(Source.status != SourceStatus.retired)
        .order_by(Source.id)
    ).all()
    return [
        {
            "id": r.id,
            "name": r.name,
            "kind": r.kind,
            "status": r.status,
            "reliability": r.reliability,
            "language": r.language,
            "last_success_at": r.last_success_at.isoformat() if r.last_success_at else None,
        }
        for r in rows
    ]


def list_documents(
    session: Session, filters: SearchFilters, limit: int = 20
) -> list[dict[str, Any]]:
    rows = session.execute(
        select(
            Document.id,
            Document.title,
            Document.url,
            Document.source_id,
            Document.published_at,
            Document.injection_suspected,
        )
        .where(*_conditions(filters))
        .order_by(REF_DATE.desc())
        .limit(limit)
    ).all()
    return [
        {
            "document_id": str(r.id),
            "title": r.title,
            "url": r.url,
            "source_id": r.source_id,
            "published_at": r.published_at.isoformat() if r.published_at else None,
            "injection_suspected": r.injection_suspected,
        }
        for r in rows
    ]


def _scope(filters: SearchFilters) -> str:
    parts = []
    if filters.date_from:
        parts.append(f"depuis le {filters.date_from.date().isoformat()}")
    if filters.countries:
        parts.append(f"pays : {', '.join(filters.countries)}")
    return f" ({'; '.join(parts)})" if parts else ""


def answer_t0(session: Session, question: str, route: Route) -> QAResponse:
    filters = route.filters
    base = {
        "question": question,
        "tier": Tier.T0,
        "intent": route.intent,
        "filters": filters.model_dump(mode="json"),
    }
    if route.list_target == "sources":
        rows = list_sources(session)
        return QAResponse(**base, answer=f"{len(rows)} source(s) au registre.", data=rows)
    if route.list_target == "documents":
        rows = list_documents(session, filters)
        return QAResponse(
            **base, answer=f"{len(rows)} document(s) les plus récents{_scope(filters)}.", data=rows
        )
    result = count_documents(session, filters, route.group_by)
    answer = (
        f"{result['total']} document(s) distinct(s){_scope(filters)}, issus de "
        f"{result['origins']} origine(s) indépendante(s)."
    )
    return QAResponse(**base, answer=answer, data=result["rows"])
