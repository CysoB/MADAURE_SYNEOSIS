"""Citation control, done by code and not by the model.

- Each cited chunk id must belong to the chunks actually provided; others are dropped.
- A claim left without any valid citation is removed and reported.
- "verified_fact" needs at least two independent origins, otherwise it is downgraded.
- The source list is rebuilt from valid citations (the model's own list is ignored).
- No valid claim left -> justified abstention.
"""

from __future__ import annotations

from dataclasses import dataclass

from synoesis.agents.schemas import AnswerClaim, Citation, LLMAnswer, RemovedClaim
from synoesis.retrieval.hybrid_search import RetrievedChunk

EXCERPT_CHARS = 400


@dataclass
class VerifiedAnswer:
    claims: list[AnswerClaim]
    removed: list[RemovedClaim]
    sources: list[Citation]

    @property
    def abstain(self) -> bool:
        return not self.claims


def citation_for(chunk: RetrievedChunk) -> Citation:
    return Citation(
        chunk_id=chunk.chunk_id,
        document_id=chunk.document_id,
        title=chunk.title,
        url=chunk.url,
        source_id=chunk.source_id,
        reliability=chunk.reliability,
        published_at=chunk.published_at,
        event_time=chunk.event_time,
        origin_cluster_id=chunk.origin_cluster_id,
        excerpt=chunk.text[:EXCERPT_CHARS],
    )


def verify_citations(answer: LLMAnswer, provided: list[RetrievedChunk]) -> VerifiedAnswer:
    by_id = {c.chunk_id: c for c in provided}
    claims: list[AnswerClaim] = []
    removed: list[RemovedClaim] = []
    cited: dict[str, Citation] = {}
    for claim in answer.claims:
        valid = list(dict.fromkeys(cid for cid in claim.chunk_ids if cid in by_id))
        invalid = [cid for cid in claim.chunk_ids if cid not in by_id]
        if not valid:
            removed.append(
                RemovedClaim(
                    text=claim.text,
                    invalid_chunk_ids=invalid,
                    reason="no citation" if not invalid else "cited chunks were not provided",
                )
            )
            continue
        status, note = claim.epistemic_status, None
        origins = {by_id[cid].origin_cluster_id for cid in valid}
        if status == "verified_fact" and len(origins) < 2:
            status, note = "reported_claim", "downgraded: fewer than two independent origins"
        if status == "prediction":
            status, note = "hypothesis", "downgraded: no forecasting in T1"
        if invalid:
            note = (note + "; " if note else "") + f"{len(invalid)} invalid citation(s) dropped"
        citations = [citation_for(by_id[cid]) for cid in valid]
        for citation in citations:
            cited.setdefault(citation.chunk_id, citation)
        claims.append(
            AnswerClaim(text=claim.text, epistemic_status=status, citations=citations, note=note)
        )
    return VerifiedAnswer(claims=claims, removed=removed, sources=list(cited.values()))
