"""Disagreements between the claims of one event: rules first, then the NLI model on what the
rules left undecided, between two near-identical sentences. Claims in two languages are read in
English when both translations are reliable; else the rules read them as they are."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

import numpy as np
from geoalchemy2.shape import to_shape
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.analysis.disputes import DETECTOR, Dispute, Statement, compare
from synoesis.core.config import Settings
from synoesis.core.models import Claim, Contradiction, Document, Event, EventUpdate
from synoesis.enrich.nli import NliModel, contradiction_score
from synoesis.processing.mt import base
from synoesis.processing.translation import lookup

MAX_PAIRS = 12
MAX_NLI_PAIRS = 3
# On 68 real pairs flagged at a lower similarity (25/12/2026), none was a contradiction: two
# claims of one event often say different things. The model only judges near-identical sentences.
NLI_SIMILARITY = 0.92
NLI = "nli"


def _cosine(a: Sequence[float] | None, b: Sequence[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    x, y = np.asarray(a), np.asarray(b)
    return float(x @ y / (np.linalg.norm(x) * np.linalg.norm(y) + 1e-9))


def quote_of(claim: Claim) -> str:
    return claim.quote or claim.text


def _statement(claim: Claim, text: str, language: str, published: Any) -> Statement:
    city = claim.precision in ("city", "place") and claim.geom is not None
    shape = to_shape(claim.geom) if city else None
    return Statement(
        text=text, language=language, subject=claim.subject or "", object=claim.object or "",
        at=published, place=claim.place if city else None,
        lonlat=(shape.x, shape.y) if shape is not None else None,
    )  # fmt: skip


def detect(
    session: Session, event: Event, claim: Claim, nli: NliModel | None, settings: Settings
) -> int:
    """Compare a claim with the others of its event; returns the number of new disagreements."""
    rows = session.execute(
        select(Claim, Document.published_at)
        .join(Document, Document.id == Claim.document_id)
        .where(Claim.event_id == event.id, Claim.document_id != claim.document_id)
        .order_by(Claim.extracted_at.desc())
        .limit(MAX_PAIRS)
    ).all()
    if not rows:
        return 0
    published = session.scalar(
        select(Document.published_at).where(Document.id == claim.document_id)
    )
    mine = base(claim.language)
    pivot = lookup(session, [quote_of(claim), *(quote_of(c) for c, _ in rows)], "en")

    def english(c: Claim) -> str | None:
        if base(c.language) == "en":
            return quote_of(c)
        found = pivot.get(quote_of(c))
        return found.text if found and found.usable else None

    found = nli_calls = 0
    scored = [(_cosine(claim.embedding, c.embedding), c, at) for c, at in rows]
    for similarity, other, at in sorted(scored, key=lambda r: -r[0]):
        theirs = base(other.language)
        left, right, languages = quote_of(claim), quote_of(other), (mine, theirs)
        if mine != theirs and (x := english(claim)) and (y := english(other)):
            left, right, languages = x, y, ("en", "en")
        dispute = compare(
            _statement(claim, left, languages[0], published),
            _statement(other, right, languages[1], at),
            similarity,
        )
        detector, score = DETECTOR, 1.0
        comparable = (
            settings.contradiction_nli_enabled
            and similarity >= NLI_SIMILARITY
            and languages[0] == languages[1]
        )
        if dispute is None and nli and comparable and nli_calls < MAX_NLI_PAIRS:
            nli_calls += 1
            detector, score = NLI, contradiction_score(nli, left, right)
            limits = settings.contradiction_thresholds
            needed = max(limits.get(x, settings.contradiction_threshold) for x in languages)
            if score >= needed:
                dispute = Dispute("negation", left[:200], right[:200], "sens opposé")
        if dispute is not None and _store(session, event, claim, other, dispute, detector, score):
            found += 1
    return found


def _store(
    session: Session, event: Event, claim: Claim, other: Claim, dispute: Dispute, detector: str,
    score: float,
) -> bool:  # fmt: skip
    one, two = (claim, dispute.left), (other, dispute.right)
    (a, shown_a), (b, shown_b) = sorted((one, two), key=lambda c: uuid.UUID(str(c[0].id)))
    exists = session.scalar(
        select(func.count())
        .select_from(Contradiction)
        .where(Contradiction.claim_a_id == a.id, Contradiction.claim_b_id == b.id)
    )
    if exists:
        return False
    kind = "statement" if detector == NLI else dispute.kind
    session.add(
        Contradiction(
            event_id=event.id, claim_a_id=a.id, claim_b_id=b.id, score=round(score, 3), kind=kind,
            detector=detector, detail={"a": shown_a, "b": shown_b, "reason": dispute.reason},
        )
    )  # fmt: skip
    session.add(
        EventUpdate(
            event_id=event.id,
            kind="contradiction",
            detail={"claims": [str(a.id), str(b.id)], "score": round(score, 3), "kind": kind},
        )
    )
    event.contradiction_count = (event.contradiction_count or 0) + 1
    return True
