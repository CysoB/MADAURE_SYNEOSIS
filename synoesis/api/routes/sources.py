from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from itertools import islice
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.api.schemas import ReliabilityOut, SourceOut
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.jobs import enqueue_job, get_redis, get_status
from synoesis.core.models import AuditLog, Claim, Document, Event, Source
from synoesis.core.storage import MemoryObjectStore
from synoesis.enrich.reliability import reliability
from synoesis.ingest.connectors.base import build_context, quota_for
from synoesis.ingest.core.admin import SourceExistsError, add_sources
from synoesis.ingest.core.health import upsert_source
from synoesis.ingest.core.probation import pauses, proposals
from synoesis.ingest.core.probation_exit import CRITERIA, recent_exits, veto
from synoesis.ingest.core.quota import QuotaState, quota_states
from synoesis.ingest.core.registry import RegistryError, build_connector
from synoesis.ingest.core.runner import config_from_row
from synoesis.ingest.core.sheet import blocked_reason

router = APIRouter(tags=["sources"])


class NewsletterStatus(BaseModel):
    id: str
    name: str
    status: str
    channel: str


@router.get("/sources/newsletters")
def newsletter_status() -> list[NewsletterStatus]:
    """Newsletter statuses only: feed URLs and Kill-the-Newsletter addresses stay private."""
    import yaml

    settings = get_settings()
    items: list[NewsletterStatus] = []
    rss = settings.sources_dir / "newsletters_rss.yaml"
    if rss.exists():
        for entry in yaml.safe_load(rss.read_text(encoding="utf-8")) or []:
            items.append(
                NewsletterStatus(
                    id=str(entry.get("id")),
                    name=str(entry.get("name")),
                    status="rss_natif",
                    channel="rss",
                )
            )
    local = settings.sources_dir / "newsletters.local.yaml"
    if local.exists():
        for entry in yaml.safe_load(local.read_text(encoding="utf-8")) or []:
            params = entry.get("params") or {}
            items.append(
                NewsletterStatus(
                    id=str(entry.get("id")),
                    name=str(entry.get("name")),
                    status=str(params.get("nl_status") or "en_attente_confirmation"),
                    channel="newsletter_feed",
                )
            )
    return items


def _reliability_counts(session: Session) -> dict[str, tuple[int, int]]:
    corroborated = func.count(Claim.id).filter(Event.independent_origins >= 2)
    rows = session.execute(
        select(Document.source_id, func.count(Claim.id), corroborated)
        .join(Document, Document.id == Claim.document_id)
        .outerjoin(Event, Event.id == Claim.event_id)
        .group_by(Document.source_id)
    ).all()
    return {sid: (n, c) for sid, n, c in rows}


def _quotas(session: Session, rows: list[Source]) -> dict[str, QuotaState]:
    sheets = {
        r.id: (r.quota_value, r.quota_period) for r in rows if r.quota_value and r.quota_period
    }
    return quota_states(session, sheets)  # type: ignore[arg-type]


def _source_out(
    r: Source, documents: int, counts: tuple[int, int], quota: QuotaState | None = None
) -> SourceOut:
    state = r.fetch_state or {}
    try:
        blocked = blocked_reason(config_from_row(r), get_settings())
    except (ValueError, RegistryError) as exc:
        blocked = f"fiche invalide ({type(exc).__name__})"
    return SourceOut(
        id=r.id,
        name=r.name,
        kind=r.kind,
        status=r.status,
        language=r.language,
        country=r.country,
        categories=list(r.categories or []),
        reliability=r.reliability,
        reliability_score=ReliabilityOut(**asdict(reliability(r.reliability, *counts))),
        fulltext=r.fulltext,
        schedule=r.schedule,
        license=r.license,
        commercial_use=r.commercial_use,
        documents=documents,
        consecutive_failures=int(state.get("failures", 0)),
        fallback_active=bool(state.get("fallback_active")),
        last_run_at=r.last_run_at,
        last_success_at=r.last_success_at,
        last_error=r.last_error,
        last_health=r.last_health,
        connector_type=r.connector_type,
        source_kind=r.source_kind,
        terms_url=None if r.kind == "newsletter_feed" else r.terms_url,
        rights_policy=r.rights_policy,
        auth_type=r.auth_type,
        secret_ref=r.secret_ref,
        blocked_reason=blocked,
        quota_value=r.quota_value,
        quota_period=r.quota_period,
        quota_used=quota.used if quota else None,
        quota_remaining=quota.remaining if quota else None,
        quota_resets_at=quota.resets_at if quota else None,
        oauth_expires_at=state.get("oauth_expires_at"),
        reliability_grade=r.reliability_grade,
        reliability_detail=r.reliability_detail or {},
    )


@router.get("/sources")
def list_sources() -> list[SourceOut]:
    with session_scope(readonly=True) as session:
        docs = dict(
            session.execute(
                select(Document.source_id, func.count()).group_by(Document.source_id)
            ).all()
        )
        counts = _reliability_counts(session)
        rows = list(session.scalars(select(Source).order_by(Source.id)))
        quotas = _quotas(session, rows)
        return [
            _source_out(r, docs.get(r.id, 0), counts.get(r.id, (0, 0)), quotas.get(r.id))
            for r in rows
        ]


class ProbationProposal(BaseModel):
    source_id: str
    name: str
    language: str | None
    country: str | None
    ready: bool
    days_without_failure: int
    documents: int
    claims: int
    corroborated_share: float | None
    flagged: int
    missing: list[str]


@router.get("/sources/probation")
def probation_proposals() -> list[ProbationProposal]:
    """Sources that could leave probation, and what is missing for the others."""
    with session_scope(readonly=True) as session:
        return [ProbationProposal(**asdict(p)) for p in proposals(session)]


class ActivationRequest(BaseModel):
    source_ids: list[str] = Field(min_length=1, max_length=100)


@router.post("/sources/probation/activate")
def activate_sources(request: ActivationRequest) -> list[str]:
    """One click for several sources. Those whose history is not good enough are refused as a
    whole: the single-source button stays available for a deliberate exception."""
    with session_scope() as session:
        ready = {p.source_id for p in proposals(session) if p.ready}
        if refused := sorted(set(request.source_ids) - ready):
            raise HTTPException(409, f"not ready to leave probation: {', '.join(refused)}")
        for source_id in request.source_ids:
            row = session.get(Source, source_id)
            assert row is not None
            row.status = "active"
            details = {"from": "probation", "to": "active", "batch": len(request.source_ids)}
            session.add(
                AuditLog(actor="analyst", action="source.status", target=source_id, details=details)
            )
        return request.source_ids


class ProbationExit(BaseModel):
    source_id: str
    name: str
    at: datetime
    status: str
    history: dict[str, Any]


class ProbationExits(BaseModel):
    criteria: list[str]
    exits: list[ProbationExit]


@router.get("/sources/exits")
def probation_exits() -> ProbationExits:
    """Sources that left probation by themselves in the last 30 days, and the criteria."""
    with session_scope(readonly=True) as session:
        rows = [
            ProbationExit(
                source_id=source.id, name=source.name, at=log.at, status=source.status,
                history=log.details.get("history") or {},
            )
            for log, source in recent_exits(session)
        ]  # fmt: skip
    return ProbationExits(criteria=list(CRITERIA), exits=rows)


@router.post("/sources/{source_id}/veto", status_code=204)
def veto_exit(source_id: str) -> None:
    """One click: back to probation, and never released again by the program."""
    with session_scope() as session:
        source = session.get(Source, source_id)
        if source is None:
            raise HTTPException(404, f"unknown source {source_id}")
        veto(session, source)


class PauseProposalOut(BaseModel):
    source_id: str
    name: str
    country: str | None
    documents: int
    claims: int
    reason: str


@router.get("/sources/pauses")
def pause_proposals(language: str = Query("ar", max_length=8)) -> list[PauseProposalOut]:
    """Redundant sources of one language. Pausing one is a click on that source."""
    with session_scope(readonly=True) as session:
        return [PauseProposalOut(**asdict(p)) for p in pauses(session, language)]


class StatusChange(BaseModel):
    status: Literal["probation", "active", "paused"]


@router.patch("/sources/{source_id}/status")
def change_status(source_id: str, change: StatusChange) -> SourceOut:
    """Activation is a human decision, logged in the audit trail."""
    with session_scope() as session:
        row = session.get(Source, source_id)
        if row is None:
            raise HTTPException(404, f"unknown source {source_id}")
        if row.status == "retired":
            raise HTTPException(409, "retired sources cannot be reactivated here")
        previous, row.status = row.status, change.status
        session.add(
            AuditLog(
                actor="api",
                action="source.status",
                target=source_id,
                details={"from": previous, "to": change.status},
            )
        )
        session.flush()
        documents = session.scalar(
            select(func.count()).select_from(Document).where(Document.source_id == source_id)
        )
        return _source_out(
            row,
            documents or 0,
            _reliability_counts(session).get(source_id, (0, 0)),
            _quotas(session, [row]).get(source_id),
        )


class AddedSource(BaseModel):
    source_id: str
    health_ok: bool
    health_detail: str


@router.post("/sources", status_code=201)
def add_source(entry: dict[str, Any]) -> AddedSource:
    """Same flow as `synoesis-ingest add`: validation, health check, probation, sync."""
    settings = get_settings()
    try:
        ((cfg, status),) = add_sources([entry], settings)
    except SourceExistsError as exc:
        raise HTTPException(409, str(exc)) from exc
    except RegistryError as exc:
        raise HTTPException(422, str(exc)) from exc
    with session_scope() as session:
        upsert_source(session, cfg, actor="api")
    return AddedSource(source_id=cfg.id, health_ok=status.ok, health_detail=status.detail)


@router.post("/sources/{source_id}/test")
def test_source(source_id: str) -> dict[str, Any]:
    """Dry-run collection: nothing is stored (raw data goes to a throwaway memory store)."""
    with session_scope(readonly=True) as session:
        row = session.get(Source, source_id)
        if row is None:
            raise HTTPException(404, f"unknown source {source_id}")
        cfg = config_from_row(row)
    ctx = build_context(get_settings(), MemoryObjectStore())
    ctx.quota = quota_for(cfg, get_settings())  # a test spends the same quota as a run
    try:
        items = list(islice(build_connector(cfg, ctx).fetch(None), 5))
    except Exception as exc:
        return {
            "source_id": source_id,
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "items": [],
        }
    finally:
        ctx.http.close()
    return {
        "source_id": source_id,
        "ok": True,
        "items": [
            {"title": i.title, "url": i.url, "published_at": i.published_at, "language": i.language}
            for i in items
        ],
    }


class IngestRequest(BaseModel):
    source_id: str | None = None


@router.post("/ingest/run", status_code=202)
def ingest_run(request: IngestRequest) -> dict[str, str]:
    job_id = enqueue_job(get_redis(get_settings().redis_url), "ingest", request.model_dump())
    return {"job_id": job_id, "status": "queued"}


@router.get("/jobs/{job_id}")
def job_status(job_id: str) -> dict[str, str]:
    status = get_status(get_redis(get_settings().redis_url), job_id)
    if not status:
        raise HTTPException(404, "unknown job")
    return status
