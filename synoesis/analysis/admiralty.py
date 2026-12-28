"""Admiralty (NATO) grading: reliability of a source A-F, credibility of a claim 1-6.

The two grades are independent: a reliable source can relay a false claim. Both are
computed from stored facts, never by a model. F and 6 mean "cannot be judged", not "bad"."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.models import Claim, Contradiction, Document, Event, Source

RELIABILITY = {
    "A": "totalement fiable",
    "B": "habituellement fiable",
    "C": "assez fiable",
    "D": "pas toujours fiable",
    "E": "peu fiable",
    "F": "fiabilité impossible à juger",
}
CREDIBILITY = {
    1: "confirmée",
    2: "probablement vraie",
    3: "possiblement vraie",
    4: "douteuse",
    5: "improbable",
    6: "impossible à juger",
}
Confidence = Literal["faible", "moyenne", "élevée"]


@dataclass(frozen=True)
class SourceHistory:
    claims: int = 0
    corroborated: int = 0  # the event is reported by at least two independent origins
    contradicted: int = 0  # an open contradiction names the claim
    denied: int = 0  # contradicted by at least two distinct origins


@dataclass(frozen=True)
class SourceGrade:
    grade: str
    claims: int
    corroborated: int
    contradicted: int
    denied: int
    reason: str


def source_grade(history: SourceHistory, min_claims: int) -> SourceGrade:
    """Net share of corroborated claims; a denial weighs twice a mere contradiction."""
    h = history
    if h.claims < min_claims:
        reason = f"{h.claims} affirmation(s) observée(s), {min_claims} nécessaires pour juger"
        return SourceGrade("F", h.claims, h.corroborated, h.contradicted, h.denied, reason)
    good = h.corroborated / h.claims
    bad = (h.contradicted + h.denied) / h.claims
    if bad >= 0.3:
        grade = "E"
    elif bad >= 0.15:
        grade = "D"
    elif good >= 0.6 and bad <= 0.02:
        grade = "A"
    elif good >= 0.35 and bad <= 0.05:
        grade = "B"
    elif good >= 0.1:
        grade = "C"
    else:
        # Never contradicted but hardly ever confirmed either: nothing to judge on.
        grade = "F"
    reason = (
        f"{h.corroborated} corroborée(s), {h.contradicted} contredite(s), "
        f"{h.denied} démentie(s) sur {h.claims}"
    )
    return SourceGrade(grade, h.claims, h.corroborated, h.contradicted, h.denied, reason)


@dataclass(frozen=True)
class Credibility:
    grade: int
    reason: str


def effective_reliability(grade: str | None, prior: str | None) -> str:
    """Computed grade when there is enough history, else the grade written in the registry."""
    return grade if grade and grade != "F" else (prior or "F")


def credibility(
    origins: int, contradictions: int, best_source: str, verdict: str | None = None
) -> Credibility:
    """`best_source` is the most reliable of the cited sources (effective reliability)."""
    if origins < 1 or verdict == "unsupported":
        return Credibility(6, "aucune preuve ne permet de juger")
    if verdict == "contradicted":
        return Credibility(5, "les preuves citées disent le contraire")
    several = f"{origins} origines indépendantes"
    if contradictions:
        if origins >= 2:
            return Credibility(3, f"{several}, mais {contradictions} contradiction(s) ouverte(s)")
        return Credibility(4, f"origine unique et {contradictions} contradiction(s) ouverte(s)")
    if origins >= 2:
        if verdict == "weak":
            return Credibility(3, f"{several}, mais preuve partielle selon le vérificateur")
        return Credibility(1, f"{several}, aucune contradiction")
    if best_source == "F":
        return Credibility(6, "origine unique, de fiabilité impossible à juger")
    if best_source in "AB":
        if verdict == "weak":
            return Credibility(3, f"origine unique fiable ({best_source}), preuve partielle")
        return Credibility(2, f"origine unique fiable ({best_source}), rien ne la contredit")
    if best_source == "C" and verdict != "weak":
        return Credibility(3, "origine unique assez fiable (C)")
    return Credibility(4, f"origine unique ({best_source}), non corroborée")


@dataclass(frozen=True)
class ConfidenceNote:
    level: Confidence
    reason: str


def confidence(origins: int, best_source: str, contradictions: int) -> ConfidenceNote:
    """Quality of the evidence, not the probability of the statement."""
    reliable = best_source in ("A", "B")
    reason = (
        f"{origins} origine(s) indépendante(s), meilleure source {best_source}, "
        f"{contradictions} contradiction(s)"
    )
    if origins < 1:
        return ConfidenceNote("faible", "aucune preuve")
    if contradictions or best_source in ("E", "F"):
        level: Confidence = "moyenne" if origins >= 3 and reliable else "faible"
    elif origins >= 3 or (origins >= 2 and reliable):
        level = "élevée"
    elif origins >= 2 or reliable:
        level = "moyenne"
    else:
        level = "faible"
    return ConfidenceNote(level, reason)


def best_reliability(values: Iterable[str | None]) -> str:
    """Most reliable letter; F (cannot be judged) comes after E on purpose."""
    return min((v for v in values if v), default="F")


def effective_by_source(session: Session, source_ids: Iterable[str]) -> dict[str, str]:
    rows = session.execute(
        select(Source.id, Source.reliability_grade, Source.reliability).where(
            Source.id.in_(set(source_ids))
        )
    )
    return {sid: effective_reliability(grade, prior) for sid, grade, prior in rows}


def _histories(session: Session) -> dict[str, SourceHistory]:
    claims = session.execute(
        select(Claim.id, Document.source_id, Document.origin_cluster_id, Event.independent_origins)
        .join(Document, Document.id == Claim.document_id)
        .outerjoin(Event, Event.id == Claim.event_id)
    ).all()
    cluster = {cid: origin for cid, _, origin, _ in claims}
    opponents: dict[object, set[object]] = {}
    for a, b in session.execute(select(Contradiction.claim_a_id, Contradiction.claim_b_id)):
        opponents.setdefault(a, set()).add(cluster.get(b))
        opponents.setdefault(b, set()).add(cluster.get(a))
    counts: dict[str, list[int]] = {}
    for cid, source_id, _, origins in claims:
        row = counts.setdefault(source_id, [0, 0, 0, 0])
        row[0] += 1
        if against := opponents.get(cid):
            row[2] += 1
            row[3] += len(against) >= 2
        elif (origins or 0) >= 2:
            row[1] += 1
    return {sid: SourceHistory(*row) for sid, row in counts.items()}


def grade_sources(session: Session, min_claims: int) -> dict[str, str]:
    histories = _histories(session)
    grades = {}
    # Rows taken in one order: two jobs that write the sources cannot block each other.
    for source in session.scalars(select(Source).order_by(Source.id).with_for_update()):
        found = source_grade(histories.get(source.id, SourceHistory()), min_claims)
        source.reliability_grade = found.grade
        source.reliability_detail = asdict(found)
        source.reliability_at = datetime.now(UTC)
        grades[source.id] = found.grade
    session.flush()
    return grades


def grade_claims(session: Session, event_ids: Iterable[object] | None = None) -> int:
    """Store the 1-6 credibility of the claims of the given events (all claims by default)."""
    query = (
        select(
            Claim.id,
            Event.independent_origins,
            Source.reliability_grade,
            Source.reliability,
        )
        .join(Document, Document.id == Claim.document_id)
        .join(Source, Source.id == Document.source_id)
        .outerjoin(Event, Event.id == Claim.event_id)
    )
    if event_ids is not None:
        query = query.where(Claim.event_id.in_(list(event_ids)))
    graded = 0
    for cid, origins, grade, prior in session.execute(query).all():
        open_contradictions = (
            session.scalar(
                select(func.count())
                .select_from(Contradiction)
                .where(or_(Contradiction.claim_a_id == cid, Contradiction.claim_b_id == cid))
            )
            or 0
        )
        found = credibility(
            max(origins or 1, 1), open_contradictions, effective_reliability(grade, prior)
        )
        session.execute(
            update(Claim)
            .where(Claim.id == cid)
            .values(credibility=found.grade, credibility_reason=found.reason)
        )
        graded += 1
    return graded


def recompute(settings: Settings) -> dict[str, int]:
    """Scheduled job: source grades first, since the claims' grades depend on them."""
    from synoesis.core.db import session_scope

    with session_scope() as session:
        grades = grade_sources(session, settings.reliability_min_claims)
        claims = grade_claims(session)
    judged = sum(grade != "F" for grade in grades.values())
    return {"sources": len(grades), "judged": judged, "claims": claims}
