"""Compute again, with the current rule, the confidence of the investigations made before it.
The answer, the claims and their verdicts are not touched."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.agents.rating import CONFIDENCE_VERSION, ReliabilityLookup, rate_claim
from synoesis.agents.t2.protocol import Evidence, T2Claim
from synoesis.core.models import Investigation


def rescore(session: Session, known: ReliabilityLookup) -> dict[str, int]:
    stats = {"rescored": 0, "without_claims": 0, "unreadable": 0}
    rows = session.scalars(
        select(Investigation).where(
            Investigation.result.is_not(None),
            Investigation.confidence_version.is_distinct_from(CONFIDENCE_VERSION),
        )
    ).all()
    for row in rows:
        result = dict(row.result or {})
        try:
            evidence = {e["id"]: Evidence.model_validate(e) for e in result.get("evidence", [])}
            claims = [T2Claim.model_validate(c) for c in result.get("claims", [])]
        except ValueError:
            row.confidence_version = row.confidence_version or "v0.4"
            stats["unreadable"] += 1
            continue
        grades = known({e.source_id for e in evidence.values() if e.source_id})
        rated = [rate_claim(c, evidence, grades).model_dump(mode="json") for c in claims]
        row.result = {**result, "claims": rated}
        row.confidence_version = CONFIDENCE_VERSION
        stats["rescored" if claims else "without_claims"] += 1
    return stats
