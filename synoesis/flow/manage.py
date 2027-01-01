"""What the user does to the sources: priority, rhythm, mode, pause, removal, proposals. Every
change is written in the audit trail; a removed source keeps its articles."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.models import AuditLog, Document, Source, SourceProposal
from synoesis.flow.sources import METADATA, Control, control_of
from synoesis.processing.pipeline import RECHECKED

SHIPPED = Path(__file__).with_name("proposals.yaml")
LOW_PER_DAY = 0.2
FAILING = 5


def change(
    session: Session, ids: list[str], control: dict[str, Any], status: str | None, actor: str
) -> list[str]:
    """Same change for several sources. An unknown one refuses the whole."""
    rows = list(session.scalars(select(Source).where(Source.id.in_(ids))))
    if absent := set(ids) - {r.id for r in rows}:
        raise KeyError(", ".join(sorted(absent)))
    done = []
    for row in rows:
        before = {**control_of(row).model_dump(), "status": row.status}
        after = Control.model_validate({**control_of(row).model_dump(), **control})
        row.control = after.model_dump()
        if status:
            _status(row, status)
        now = {**after.model_dump(), "status": row.status}
        changes = {k: [before[k], now[k]] for k in now if before[k] != now[k]}
        if changes:
            session.add(
                AuditLog(actor=actor, action="source.control", target=row.id, details=changes)
            )
            done.append(row.id)
    return done


def _status(row: Source, status: str) -> None:
    """`resume` gives back the state before the pause or the removal."""
    profile = dict(row.profile or {})
    if status in ("paused", "retired"):
        if row.status not in ("paused", "retired"):
            profile["status_before"] = row.status
        row.status = status
    elif status == "resume":
        if row.status in ("paused", "retired"):
            row.status = profile.pop("status_before", "probation")
    else:
        row.status = status
    row.profile = profile


def release(session: Session, source_id: str, limit: int = 2000) -> int:
    """Articles kept as « metadata only » enter the analysis. Their page is read again when the
    site allows the full text."""
    now = datetime.now(UTC)
    chosen = (
        select(Document.id)
        .where(Document.source_id == source_id, Document.hold == METADATA)
        .order_by(Document.collected_at.desc())
        .limit(limit)
    )
    done = session.execute(
        update(Document)
        .where(Document.id.in_(chosen))
        .values(hold=None)
        .execution_options(synchronize_session=False)
    )
    row = session.get(Source, source_id)
    if row is not None and row.fulltext == "allowed":
        session.execute(
            update(Document)
            .where(
                Document.source_id == source_id,
                Document.hold.is_(None),
                Document.channel.in_(RECHECKED),
                Document.recheck_at.is_(None),
                Document.collected_at > now - timedelta(days=7),
            )
            .values(recheck_at=now)
            .execution_options(synchronize_session=False)
        )
    return int(getattr(done, "rowcount", 0) or 0)


# --- proposals ----------------------------------------------------------------------------------


def ensure_proposals(session: Session) -> int:
    """The candidates shipped with the application become proposals, once."""
    known = set(session.scalars(select(SourceProposal.id)))
    added = 0
    for line in yaml.safe_load(SHIPPED.read_text(encoding="utf-8")):
        if line["id"] in known:
            continue
        followed = session.get(Source, line["entry"]["id"]) is not None
        session.add(
            SourceProposal(
                id=line["id"], kind=line["kind"], title=line["title"], reason=line["reason"],
                payload={k: line[k] for k in ("entry", "retire", "retire_prefix") if k in line},
                status="accepted" if followed else "proposed",
            )
        )  # fmt: skip
        added += 1
    return added


def decide(session: Session, settings: Settings, proposal_id: str, accept: bool) -> dict[str, Any]:
    """Applied only here, on a click. The checks of a new source are the same as by hand."""
    from synoesis.ingest.core.admin import add_sources
    from synoesis.ingest.core.health import upsert_source

    row = session.get(SourceProposal, proposal_id)
    if row is None:
        raise KeyError(proposal_id)
    if row.status == "accepted":
        raise ValueError("déjà acceptée")
    out: dict[str, Any] = {"id": row.id, "retired": []}
    if accept:
        ((cfg, health),) = add_sources([row.payload["entry"]], settings)
        upsert_source(session, cfg, actor="analyst")
        session.flush()
        out |= {"source_id": cfg.id, "health_ok": health.ok, "health_detail": health.detail}
        # The old channel leaves only if the new one really answers.
        if health.ok:
            old = list(row.payload.get("retire") or [])
            if prefix := row.payload.get("retire_prefix"):
                old += session.scalars(
                    select(Source.id).where(
                        Source.id.startswith(prefix, autoescape=True), Source.status != "retired"
                    )
                )
            out["retired"] = change(
                session, [i for i in old if session.get(Source, i)], {}, "retired", "analyst"
            )
    row.status = "accepted" if accept else "dismissed"
    row.decided_at = datetime.now(UTC)
    return out


_YIELD = text("""
select s.id, s.name, s.language, s.country, s.status,
       count(d.id) filter (where d.collected_at > :since) as documents,
       count(d.id) filter (where d.collected_at > :since and d.duplicate_of is not null) as copies,
       coalesce((s.fetch_state->>'failures')::int, 0) as failures,
       s.fetch_state->>'failure_kind' as failure_kind,
       (select min(r.started_at) from ingest_runs r where r.source_id = s.id) as first_run
from sources s left join documents d on d.source_id = s.id
where s.status not in ('retired', 'paused') and s.kind in ('rss', 'sitemap', 'listing', 'scrape')
group by s.id
""")
KIND_FR = {
    "refus": "le site refuse les robots", "injoignable": "le site ne répond pas",
    "erreur serveur": "le site est en erreur", "limite de débit": "le site limite le débit",
}  # fmt: skip


def suggestions(session: Session, days: int = 7) -> list[dict[str, Any]]:
    """Sources that bring little, fail often or repeat others. Shown, never applied. Counted over
    the last days of collection, so that a pause does not accuse anybody."""
    last = session.scalar(select(func.max(Document.collected_at)))
    if last is None:
        return []
    since = last - timedelta(days=days)
    out = []
    for r in session.execute(_YIELD, {"since": since}):
        seen_days = (last - r.first_run).days if r.first_run else 0
        line = {"source_id": r.id, "name": r.name, "language": r.language, "country": r.country}
        if r.failures >= FAILING:
            why = KIND_FR.get(r.failure_kind or "", "motif non précisé")
            out.append(
                {**line, "why": "échec", "action": "paused",
                 "sentence": f"{r.failures} échecs de suite : {why}."}
            )  # fmt: skip
        elif seen_days >= 3 and r.documents < LOW_PER_DAY * min(days, seen_days):
            out.append(
                {**line, "why": "faible apport", "action": "basse",
                 "sentence": f"{r.documents} article(s) en {min(days, seen_days)} jours."}
            )  # fmt: skip
        elif r.documents >= 20 and r.copies / r.documents >= 0.6:
            out.append(
                {**line, "why": "redondance", "action": "basse",
                 "sentence": f"{round(100 * r.copies / r.documents)} % de copies d'autres sources."}
            )  # fmt: skip
    return sorted(out, key=lambda s: (s["why"] != "échec", s["why"], s["source_id"]))
