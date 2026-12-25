"""Admiralty grades and confidence of the claims shown to the analyst (T1 and T2)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from synoesis.agents.schemas import ClaimRating, QAResponse
from synoesis.agents.t2.protocol import Evidence, T2Claim
from synoesis.analysis.admiralty import (
    best_reliability,
    confidence,
    credibility,
    effective_reliability,
)
from synoesis.core.models import Claim, Event, Source

# source ids -> effective reliability (computed grade, else the registry one)
ReliabilityLookup = Callable[[Iterable[str]], Mapping[str, str]]
_ORDER = {"faible": 0, "moyenne": 1, "élevée": 2}


def count_origins(clusters: set[str], publishers: set[str], confirmed: int) -> int:
    """A publisher never confirms itself: six records of one database are one origin.
    `confirmed` is the count already established on a cited event."""
    return max(min(len(clusters), len(publishers)), confirmed)


def rate(origins: int, contradictions: int, best: str, verdict: str | None) -> ClaimRating:
    graded = credibility(origins, contradictions, best, verdict)
    trust = confidence(origins, best, contradictions)
    return ClaimRating(
        source_reliability=best,
        credibility=graded.grade,
        credibility_reason=graded.reason,
        confidence=trust.level,
        confidence_reason=trust.reason,
    )


def rate_stored_claim(claim: Claim, source: Source, event: Event) -> ClaimRating:
    """The source's letter and the claim's figure, side by side and never combined."""
    letter = effective_reliability(source.reliability_grade, source.reliability)
    trust = confidence(event.independent_origins or 0, letter, event.contradiction_count or 0)
    return ClaimRating(
        source_reliability=letter,
        credibility=claim.credibility or 6,
        credibility_reason=claim.credibility_reason or "pas encore évaluée",
        confidence=trust.level,
        confidence_reason=trust.reason,
    )


def rate_answer(response: QAResponse, lookup: ReliabilityLookup) -> QAResponse:
    if not response.claims:
        return response
    known = lookup({c.source_id for claim in response.claims for c in claim.citations})
    events = {cid: event for event in response.events for cid in event.chunk_ids}
    claims = []
    for claim in response.claims:
        cited = {e.event_id: e for c in claim.citations if (e := events.get(c.chunk_id))}
        origins = count_origins(
            {c.origin_cluster_id or c.document_id for c in claim.citations},
            {c.source_id for c in claim.citations},
            max((e.independent_origins for e in cited.values()), default=0),
        )
        best = best_reliability(known.get(c.source_id, c.reliability) for c in claim.citations)
        disputes = sum(e.contradiction_count for e in cited.values())
        rating = rate(origins, disputes, best, claim.verdict)
        claims.append(claim.model_copy(update={"rating": rating}))
    weakest = min((c.rating for c in claims), key=lambda r: _ORDER[r.confidence])
    return response.model_copy(
        update={
            "claims": claims,
            "confidence": weakest.confidence,
            "confidence_reason": weakest.confidence_reason,
        }
    )


def rate_claim(
    claim: T2Claim, evidence: Mapping[str, Evidence], known: Mapping[str, str]
) -> T2Claim:
    cited = [evidence[i] for i in claim.evidence_ids if i in evidence]
    origins = count_origins(
        {e.origin_cluster_id or e.id for e in cited},
        {e.source_id or e.id for e in cited},
        max((e.independent_origins for e in cited), default=0),
    )
    disputes = {e.event_id or e.id: e.contradiction_count for e in cited}
    best = best_reliability(known.get(e.source_id or "", e.reliability or "") for e in cited)
    rating = rate(origins, sum(disputes.values()), best, claim.verdict)
    return claim.model_copy(update={"rating": rating})


# Version of the rule that computed a confidence, stored and shown with it.
CONFIDENCE_VERSION = "v0.6"
