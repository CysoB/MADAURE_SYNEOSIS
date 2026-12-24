"""Persist read-time inferences without erasing earlier versions.

Stances become bi-temporal `relations` rows. A changed label closes the open version
(`recorded_to`, `valid_to`) and inserts a new one. Factions require the same pair to
appear in at least two documents; a single dépêche never creates a group.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from synoesis.analysis.reading import stance_of
from synoesis.core.models import Claim, Document, EpistemicStatus, FactionHypothesis, Relation

STANCE_VERSION = "stance-v1"


def stance_decision(current: str | None, new: str) -> str:
    if current is None:
        return "insert"
    if current == new:
        return "accumulate"
    return "version"


def eligible_pairs(
    observations: list[tuple[str, str, str, str]],
) -> dict[tuple[str, str, str], set[str]]:
    """`(document_id, left, right, label)` -> pairs seen in two or more documents."""
    docs: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for document_id, left, right, label in observations:
        lo, hi = sorted((left, right))
        docs[(lo, hi, label)].add(document_id)
    return {pair: seen for pair, seen in docs.items() if len(seen) >= 2}


def apply_stance(
    session: Session,
    left: uuid.UUID,
    right: uuid.UUID,
    label: str,
    *,
    valid_from: datetime | None,
    claim_id: uuid.UUID,
    confidence: float,
    event_id: uuid.UUID | None,
) -> str:
    lo, hi = sorted((left, right), key=str)
    key = f"stance:{lo}:{hi}"[:200]
    current = session.scalar(
        select(Relation).where(Relation.edge_key == key, Relation.recorded_to.is_(None))
    )
    decision = stance_decision(current.label if current else None, label)
    now = datetime.now(UTC)
    if decision == "accumulate" and current is not None:
        ids = list(current.claim_ids or [])
        if claim_id not in ids:
            ids.append(claim_id)
            current.claim_ids = ids
            flag_modified(current, "claim_ids")
        current.confidence = max(current.confidence or 0.0, confidence)
        current.weight = float(len(ids))
        if event_id and current.dst_event_id is None:
            current.dst_event_id = event_id
        return decision
    if decision == "version" and current is not None:
        current.recorded_to = now
        current.valid_to = valid_from or now
        session.flush()
    session.add(
        Relation(
            edge_key=key,
            src_entity_id=lo,
            dst_entity_id=hi,
            dst_event_id=event_id,
            relation_type="stance",
            label=label,
            weight=1.0,
            valid_from=valid_from,
            recorded_from=now,
            epistemic_status=EpistemicStatus.inference,
            claim_ids=[claim_id],
            confidence=confidence,
            extractor="lexical-cue",
            prompt_version=STANCE_VERSION,
        )
    )
    return decision


def materialize_stances(session: Session, limit: int = 2000) -> dict[str, int]:
    claims = session.scalars(
        select(Claim)
        .where(Claim.entity_ids.is_not(None))
        .order_by(Claim.extracted_at.asc())
        .limit(limit)
    ).all()
    counts = {"insert": 0, "accumulate": 0, "version": 0, "skipped": 0}
    for claim in claims:
        ids = list(claim.entity_ids or [])
        if len(ids) < 2:
            counts["skipped"] += 1
            continue
        found = stance_of(f"{claim.text} {claim.quote or ''}")
        if found is None:
            counts["skipped"] += 1
            continue
        capped = ids[:6]
        for index, left in enumerate(capped):
            for right in capped[index + 1 :]:
                decision = apply_stance(
                    session,
                    left,
                    right,
                    found.stance,
                    valid_from=claim.time_from or claim.extracted_at,
                    claim_id=claim.id,
                    confidence=found.confidence,
                    event_id=claim.event_id,
                )
                counts[decision] += 1
    return counts


def _kind(label: str, texts: list[str]) -> str:
    blob = " ".join(texts).lower()
    if label in {"ally", "partner"} and any(
        word in blob for word in ("alliance", "traité", "traite", "treaty")
    ):
        return "official_alliance"
    if label in {"ally", "partner"}:
        return "coalition"
    if label in {"hostile", "conflict"}:
        return "opposition"
    return "discursive"


def materialize_factions(session: Session) -> dict[str, int]:
    rows = session.execute(
        select(
            Claim.id,
            Claim.document_id,
            Claim.entity_ids,
            Claim.text,
            Claim.quote,
            Claim.event_id,
            Claim.time_from,
        )
        .join(Document, Document.id == Claim.document_id)
        .where(Claim.entity_ids.is_not(None))
        .order_by(Claim.extracted_at.desc())
        .limit(2000)
    ).all()
    observations: list[tuple[str, str, str, str]] = []
    evidence: dict[tuple[str, str, str], list] = defaultdict(list)
    for claim_id, document_id, entity_ids, text, quote, event_id, time_from in rows:
        ids = list(entity_ids or [])
        if len(ids) < 2:
            continue
        found = stance_of(f"{text} {quote or ''}")
        if found is None:
            continue
        capped = [str(item) for item in ids[:6]]
        for index, left in enumerate(capped):
            for right in capped[index + 1 :]:
                lo, hi = sorted((left, right))
                observations.append((str(document_id), lo, hi, found.stance))
                evidence[(lo, hi, found.stance)].append(
                    (claim_id, event_id, time_from, f"{text} {quote or ''}")
                )
    kept = eligible_pairs(observations)
    parent: dict[tuple[str, str], str] = {}

    def find(label: str, node: str) -> str:
        parent.setdefault((label, node), node)
        while parent[(label, node)] != node:
            parent[(label, node)] = parent[(label, parent[(label, node)])]
            node = parent[(label, node)]
        return node

    for (left, right, label), _docs in kept.items():
        ra, rb = find(label, left), find(label, right)
        if ra != rb:
            parent[(label, rb)] = ra
    grouped: dict[tuple[str, str], set[str]] = defaultdict(set)
    for left, right, label in kept:
        root = find(label, left)
        grouped[(label, root)].update({left, right})
    now = datetime.now(UTC)
    written = 0
    seen_signatures: set[str] = set()
    for (label, _root), members in grouped.items():
        if len(members) < 2:
            continue
        signature = f"{label}:" + ",".join(sorted(members))
        seen_signatures.add(signature)
        pair_keys = [
            pair for pair in kept if pair[2] == label and pair[0] in members and pair[1] in members
        ]
        possible = len(members) * (len(members) - 1) / 2
        claim_ids: list[uuid.UUID] = []
        event_ids: list[uuid.UUID] = []
        texts: list[str] = []
        documents: set[str] = set()
        earliest: datetime | None = None
        degree: dict[str, int] = defaultdict(int)
        for pair in pair_keys:
            documents.update(kept[pair])
            degree[pair[0]] += 1
            degree[pair[1]] += 1
            for claim_id, event_id, time_from, text in evidence[pair]:
                if claim_id not in claim_ids:
                    claim_ids.append(claim_id)
                if event_id and event_id not in event_ids:
                    event_ids.append(event_id)
                texts.append(text)
                if time_from and (earliest is None or time_from < earliest):
                    earliest = time_from
        cohesion = round(len(pair_keys) / possible, 2) if possible else 0.0
        confidence = round(min(1.0, len(documents) / 3), 2)
        central = sorted(degree, key=degree.get, reverse=True)[:3]
        kind = _kind(label, texts)
        current = session.scalar(
            select(FactionHypothesis).where(
                FactionHypothesis.signature == signature,
                FactionHypothesis.recorded_to.is_(None),
            )
        )
        payload = dict(
            kind=kind,
            label=label,
            member_ids=[uuid.UUID(item) for item in sorted(members)],
            central_ids=[uuid.UUID(item) for item in central],
            claim_ids=claim_ids[:24],
            event_ids=event_ids[:24],
            cohesion=cohesion,
            confidence=confidence,
            valid_from=earliest,
            method="recurrent-stance",
            epistemic_status=EpistemicStatus.hypothesis,
        )
        if current is None:
            session.add(FactionHypothesis(signature=signature, detected_at=now, **payload))
        else:
            for key, value in payload.items():
                setattr(current, key, value)
            flag_modified(current, "member_ids")
            flag_modified(current, "claim_ids")
            flag_modified(current, "event_ids")
            flag_modified(current, "central_ids")
        written += 1
    closed = 0
    open_rows = session.scalars(
        select(FactionHypothesis).where(FactionHypothesis.recorded_to.is_(None))
    ).all()
    for row in open_rows:
        if row.method == "recurrent-stance" and row.signature not in seen_signatures:
            row.recorded_to = now
            closed += 1
    return {"groups": written, "closed": closed}
