"""Cross-domain links between stored events.

A pair gets one kind, chosen from the strongest evidence that is actually present.
Semantic similarity stays `thematic`. It is never promoted to influence or causality.
Causality is stored only when a collected claim uses an explicit causal cue.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from synoesis.core.models import Claim, Document, EpistemicStatus, Event, EventCorrelation
from synoesis.enrich.events import cosine

METHOD = "correlate-v1"
CAUSAL = re.compile(
    r"\b(a causé|ont causé|provoqué par|a provoqué|led to|resulted in|because of|en raison "
    r"de|à cause de)\b",
    re.I,
)
INFLUENCE = re.compile(
    r"\b(après|suite à|following|after|en réaction|in response|triggered)\b",
    re.I,
)
KIND_RANK = {
    "documented_causality": 5,
    "potential_influence": 4,
    "same_coverage": 3,
    "contextual": 2,
    "thematic": 1,
}


def choose_kind(
    *,
    causal: bool,
    influence: bool,
    shared_documents: int,
    shared_entities: int,
    days: float | None,
    similarity: float,
    categories_differ: bool,
) -> str | None:
    if causal:
        return "documented_causality"
    if influence:
        return "potential_influence"
    if shared_documents:
        return "same_coverage"
    if shared_entities and days is not None and days <= 10:
        return "contextual"
    if similarity >= 0.62 and categories_differ:
        return "thematic"
    return None


def _days(left: datetime | None, right: datetime | None) -> float | None:
    if left is None or right is None:
        return None
    return abs((left - right).total_seconds()) / 86400


def materialize_correlations(session: Session) -> dict[str, int]:
    events = list(session.scalars(select(Event)))
    claims = list(session.scalars(select(Claim).where(Claim.event_id.is_not(None))))
    by_event: dict[uuid.UUID, list[Claim]] = defaultdict(list)
    for claim in claims:
        if claim.event_id:
            by_event[claim.event_id].append(claim)
    docs = {
        row.id: row
        for row in session.scalars(
            select(Document).where(
                Document.id.in_({claim.document_id for claim in claims} or {uuid.uuid4()})
            )
        )
    }
    chosen: dict[str, dict] = {}
    for index, left in enumerate(events):
        left_claims = by_event.get(left.id, [])
        left_docs = {claim.document_id for claim in left_claims}
        left_entities = set(left.entity_ids or [])
        left_text = " ".join(claim.text or "" for claim in left_claims)
        for right in events[index + 1 :]:
            right_claims = by_event.get(right.id, [])
            right_docs = {claim.document_id for claim in right_claims}
            shared_docs = left_docs & right_docs
            shared_entities = left_entities & set(right.entity_ids or [])
            similarity = cosine(left.embedding, right.embedding)
            gap = _days(left.time_from, right.time_from)
            right_text = " ".join(claim.text or "" for claim in right_claims)
            blob = f"{left_text} {right_text}"
            causal = bool(CAUSAL.search(blob)) and bool(shared_entities or shared_docs)
            earlier, later = (
                (left, right)
                if (left.time_from or left.created_at) <= (right.time_from or right.created_at)
                else (right, left)
            )
            later_text = " ".join(claim.text or "" for claim in by_event.get(later.id, []))
            influence = (
                bool(shared_entities)
                and gap is not None
                and gap <= 14
                and bool(INFLUENCE.search(later_text))
                and earlier.id != later.id
            )
            kind = choose_kind(
                causal=causal,
                influence=influence,
                shared_documents=len(shared_docs),
                shared_entities=len(shared_entities),
                days=gap,
                similarity=similarity,
                categories_differ=left.category != right.category,
            )
            if kind is None:
                continue
            lo, hi = sorted((left.id, right.id), key=str)
            signature = f"{kind}:{lo}:{hi}"
            confidence = {
                "documented_causality": 0.62,
                "potential_influence": 0.48,
                "same_coverage": 0.74,
                "contextual": min(0.7, 0.4 + 0.08 * len(shared_entities)),
                "thematic": round(min(0.65, similarity * 0.7), 3),
            }[kind]
            sources = sorted(
                {docs[doc_id].source_id for doc_id in (left_docs | right_docs) if doc_id in docs}
            )
            claim_ids = [claim.id for claim in left_claims + right_claims][:12]
            explanation = {
                "documented_causality": "Une assertion collectée emploie un lien causal "
                "explicite, et les deux événements partagent une entité ou un document.",
                "potential_influence": "L'événement le plus tardif contient un marqueur de "
                "suite, avec une entité commune. Ce n'est pas une causalité.",
                "same_coverage": "Au moins un document collecté couvre les deux événements.",
                "contextual": "Entités communes et dates proches. Lien de contexte, pas de cause.",
                "thematic": f"Similarité des vecteurs d'événements ({similarity:.2f}) entre "
                f"catégories distinctes. Ce n'est pas une causalité.",
            }[kind]
            chosen[signature] = dict(
                kind=kind,
                left_event_id=lo,
                right_event_id=hi,
                confidence=confidence,
                explanation=explanation,
                shared_entity_ids=list(shared_entities),
                source_ids=sources[:12],
                claim_ids=claim_ids,
                epistemic_status=EpistemicStatus.reported_claim
                if kind == "documented_causality"
                else EpistemicStatus.inference,
            )
    now = datetime.now(UTC)
    written = 0
    for signature, payload in chosen.items():
        current = session.scalar(
            select(EventCorrelation).where(
                EventCorrelation.signature == signature,
                EventCorrelation.recorded_to.is_(None),
            )
        )
        if current is None:
            session.add(
                EventCorrelation(signature=signature, method=METHOD, recorded_from=now, **payload)
            )
        else:
            for key, value in payload.items():
                setattr(current, key, value)
            flag_modified(current, "shared_entity_ids")
            flag_modified(current, "source_ids")
            flag_modified(current, "claim_ids")
        written += 1
    closed = 0
    for row in session.scalars(
        select(EventCorrelation).where(
            EventCorrelation.recorded_to.is_(None),
            EventCorrelation.method == METHOD,
        )
    ):
        if row.signature not in chosen:
            row.recorded_to = now
            closed += 1
    kinds: dict[str, int] = defaultdict(int)
    for payload in chosen.values():
        kinds[payload["kind"]] += 1
    return {"written": written, "closed": closed, **kinds}
