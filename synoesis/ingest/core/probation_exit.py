"""Automatic end of probation, on criteria anyone can check, with a veto.

A source leaves probation by itself when its own history meets every criterion below. The exit
is written in the audit log and notified. One click in Sources puts it back, for good: a
vetoed source is never proposed again by this program."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from synoesis.core.models import AuditLog, Document, IngestRun, Source
from synoesis.processing.mt import base

ACTION, VETO = "source.auto_exit", "source.veto"
MIN_DAYS = 14  # between the first collection and today
MIN_RUNS = 10
MIN_SUCCESS = 0.90
MIN_DOCUMENTS = 10
MIN_TEXT = 0.80  # share of documents with a readable text, where the terms allow it
TEXT_CHARS, EXCERPT_CHARS = 200, 40  # whole article allowed, or the excerpt of the feed only
MIN_LANGUAGE = 0.90
MAX_DUPLICATES = 0.50
CRITERIA = (
    f"{MIN_DAYS} jours d'observation et {MIN_RUNS} collectes au moins",
    f"{MIN_SUCCESS:.0%} de collectes réussies",
    f"{MIN_DOCUMENTS} documents, dont {MIN_TEXT:.0%} avec un texte exploitable : "
    f"{TEXT_CHARS} caractères si l'article peut être lu, {EXCERPT_CHARS} pour l'extrait d'un flux",
    f"{MIN_LANGUAGE:.0%} des documents dans la langue déclarée",
    f"{MAX_DUPLICATES:.0%} de doublons au plus",
    "aucun document signalé pour injection",
)


@dataclass(frozen=True)
class History:
    days: int = 0
    runs: int = 0
    successes: int = 0
    documents: int = 0
    with_text: int = 0
    in_language: int = 0
    duplicates: int = 0
    flagged: int = 0
    reads_text: bool = True  # False: structured data (earthquakes, fires), no prose
    declared_language: bool = True


@dataclass(frozen=True)
class Verdict:
    source_id: str
    history: History
    missing: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return not self.missing


def failures(h: History) -> list[str]:
    """Criteria not met yet, in plain words. Empty: the source may leave probation."""
    out = []
    if h.days < MIN_DAYS:
        out.append(f"{h.days} jour(s) d'observation sur {MIN_DAYS}")
    if h.runs < MIN_RUNS:
        out.append(f"{h.runs} collecte(s) sur {MIN_RUNS}")
    if h.runs and h.successes / h.runs < MIN_SUCCESS:
        out.append(f"{h.successes / h.runs:.0%} de collectes réussies, {MIN_SUCCESS:.0%} demandés")
    if h.documents < MIN_DOCUMENTS:
        out.append(f"{h.documents} document(s) sur {MIN_DOCUMENTS}")
    if h.documents:
        checks = [
            (h.reads_text, h.with_text, MIN_TEXT, "avec un texte exploitable"),
            (h.declared_language, h.in_language, MIN_LANGUAGE, "dans la langue déclarée"),
        ]
        for applies, count, least, label in checks:
            if applies and count / h.documents < least:
                out.append(f"{count / h.documents:.0%} de documents {label}, {least:.0%} demandés")
        if h.duplicates / h.documents > MAX_DUPLICATES:
            out.append(
                f"{h.duplicates / h.documents:.0%} de doublons, {MAX_DUPLICATES:.0%} au plus"
            )
    if h.flagged:
        out.append(f"{h.flagged} document(s) signalé(s) pour injection")
    return out


def vetoed(source: Source) -> bool:
    return bool((source.profile or {}).get("probation_veto"))


def verdicts(session: Session, now: datetime | None = None) -> list[Verdict]:
    now = now or datetime.now(UTC)
    runs = {
        row[0]: row[1:]
        for row in session.execute(
            select(
                IngestRun.source_id,
                func.min(IngestRun.started_at),
                func.count(),
                func.count().filter(IngestRun.status == "success"),
            ).group_by(IngestRun.source_id)
        )
    }
    body_text = func.coalesce(Document.text, Document.summary, "")
    body = func.length(body_text)
    language = func.split_part(func.lower(Document.language), "-", 1)
    documents = {
        row[0]: row[1:]
        for row in session.execute(
            select(
                Document.source_id,
                func.count(),
                func.count().filter(
                    body >= case((Source.fulltext == "allowed", TEXT_CHARS), else_=EXCERPT_CHARS),
                    body_text.not_like("%</%"),  # markup left in the text: bad extraction
                ),
                func.count().filter(
                    or_(
                        language == func.split_part(func.lower(Source.language), "-", 1),
                        Document.language.is_(None),
                    )
                ),
                func.count(Document.duplicate_of),
                func.count().filter(Document.injection_suspected.is_(True)),
            )
            .join(Source, Source.id == Document.source_id)
            .group_by(Document.source_id)
        )
    }
    out = []
    probation = select(Source).where(Source.status == "probation").order_by(Source.id)
    for source in session.scalars(probation.with_for_update()):
        first, total, good = runs.get(source.id, (None, 0, 0))
        n, text, same, copies, flagged = documents.get(source.id, (0, 0, 0, 0, 0))
        history = History(
            days=(now - first) // timedelta(days=1) if first else 0,
            runs=total, successes=good, documents=n, with_text=text, in_language=same,
            duplicates=copies, flagged=flagged, reads_text=not source.kind.startswith("api"),
            declared_language=bool(base(source.language)),
        )  # fmt: skip
        out.append(Verdict(source.id, history, failures(history)))
    return out


def release(session: Session, now: datetime | None = None) -> list[str]:
    """Activate every source that meets the criteria, except the vetoed ones."""
    done = []
    for verdict in verdicts(session, now):
        source = session.get(Source, verdict.source_id)
        if not verdict.ready or source is None or vetoed(source):
            continue
        source.status = "active"
        details: dict[str, Any] = {
            "from": "probation", "to": "active", "history": asdict(verdict.history),
        }  # fmt: skip
        session.add(AuditLog(actor="system", action=ACTION, target=source.id, details=details))
        done.append(source.id)
    return done


def veto(session: Session, source: Source, now: datetime | None = None) -> None:
    """The analyst refuses the exit: back to probation, and never released again by itself."""
    at = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    previous, source.status = source.status, "probation"
    source.profile = {**(source.profile or {}), "probation_veto": at}
    details = {"from": previous, "to": "probation"}
    session.add(AuditLog(actor="analyst", action=VETO, target=source.id, details=details))


def recent_exits(session: Session, days: int = 30) -> list[tuple[AuditLog, Source]]:
    since = datetime.now(UTC) - timedelta(days=days)
    rows = session.execute(
        select(AuditLog, Source)
        .join(Source, Source.id == AuditLog.target)
        .where(AuditLog.action == ACTION, AuditLog.at >= since)
        .order_by(AuditLog.at.desc())
    ).all()
    return [(log, source) for log, source in rows if not vetoed(source)]
