"""Proposals to end the probation of a source. A proposal is only a reading of its history:
the status changes when a person clicks, never here."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.core.models import Claim, Document, Event, IngestRun, Source

MIN_DAYS = 3
MIN_DOCUMENTS = 10
MIN_CLAIMS = 5
MIN_CORROBORATED = 0.1


@dataclass(frozen=True)
class Proposal:
    source_id: str
    name: str
    language: str | None
    country: str | None
    ready: bool
    days_without_failure: int
    documents: int
    claims: int
    corroborated_share: float | None  # None: too few claims to say anything
    flagged: int
    missing: list[str] = field(default_factory=list)  # what still prevents the proposal


def assess(
    *, days: int, documents: int, claims: int, corroborated: int, flagged: int
) -> tuple[float | None, list[str]]:
    share = corroborated / claims if claims >= MIN_CLAIMS else None
    missing = []
    if days < MIN_DAYS:
        missing.append(f"{days} jour(s) sans échec sur {MIN_DAYS} demandés")
    if documents < MIN_DOCUMENTS:
        missing.append(f"{documents} document(s) sur {MIN_DOCUMENTS} demandés")
    if share is None:
        missing.append(f"{claims} affirmation(s) sur {MIN_CLAIMS} pour juger la corroboration")
    elif share < MIN_CORROBORATED:
        missing.append(f"{share:.0%} d'affirmations corroborées, {MIN_CORROBORATED:.0%} demandés")
    if flagged:
        missing.append(f"{flagged} document(s) signalé(s) pour injection")
    return share, missing


def proposals(session: Session, now: datetime | None = None) -> list[Proposal]:
    now = now or datetime.now(UTC)
    documents = _by_source(
        session, select(Document.source_id, func.count(),
                        func.count().filter(Document.injection_suspected.is_(True)))
    )  # fmt: skip
    claims = _by_source(
        session,
        select(
            Document.source_id,
            func.count(Claim.id),
            func.count(Claim.id).filter(Event.independent_origins >= 2),
        )
        .join(Claim, Claim.document_id == Document.id)
        .outerjoin(Event, Event.id == Claim.event_id),
    )
    first_good = dict(
        session.execute(
            select(IngestRun.source_id, func.min(IngestRun.started_at))
            .where(IngestRun.status == "success")
            .group_by(IngestRun.source_id)
        ).tuples()
    )
    last_bad = dict(
        session.execute(
            select(IngestRun.source_id, func.max(IngestRun.started_at))
            .where(IngestRun.status == "failed")
            .group_by(IngestRun.source_id)
        ).tuples()
    )
    out = []
    for source in session.scalars(select(Source).where(Source.status == "probation")):
        since = max(
            (d for d in (first_good.get(source.id), last_bad.get(source.id)) if d), default=now
        )
        if source.id not in first_good:
            since = now
        docs, flagged = documents.get(source.id, (0, 0))
        n_claims, corroborated = claims.get(source.id, (0, 0))
        days = max(0, (now - since) // timedelta(days=1))
        share, missing = assess(days=days, documents=docs, claims=n_claims,
                                corroborated=corroborated, flagged=flagged)  # fmt: skip
        out.append(
            Proposal(
                source_id=source.id, name=source.name, language=source.language,
                country=source.country, ready=not missing, days_without_failure=days,
                documents=docs, claims=n_claims, corroborated_share=share, flagged=flagged,
                missing=missing,
            )
        )  # fmt: skip
    return sorted(out, key=lambda p: (not p.ready, len(p.missing), -p.documents))


def _by_source(session: Session, query: Any) -> dict[str, tuple[int, int]]:
    rows = session.execute(query.group_by(Document.source_id)).all()
    return {row[0]: (row[1], row[2]) for row in rows}
