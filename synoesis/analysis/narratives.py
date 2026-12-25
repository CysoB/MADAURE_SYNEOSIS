"""Narratives (close statements repeated by several sources over a week) and near-identical
posts published within hours by several accounts.

Neither says that anyone coordinates: people quote the same dispatch, or copy each other.
The screen shows what was measured, never who would be behind it."""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from synoesis.core.models import Claim, Document, Narrative

WINDOW = timedelta(days=7)
SIMILARITY = 0.72
MIN_SOURCES, MIN_CLAIMS, MIN_ORIGINS = 3, 4, 2
MAX_CLAIMS = 4000
POSTS_WINDOW = timedelta(hours=6)
POSTS_SIMILARITY = 0.8
MIN_ACCOUNTS = 3
SOCIAL = ("bluesky", "telegram")
WARNING = (
    "Publications presque identiques, rapprochées dans le temps. Une reprise de dépêche, une "
    "citation ou une copie suffisent à l'expliquer : ce n'est pas une preuve de coordination, "
    "et personne n'est désigné."
)


@dataclass(frozen=True)
class Statement:
    id: uuid.UUID
    document_id: uuid.UUID
    event_id: uuid.UUID | None
    source: str
    origin: uuid.UUID
    at: datetime
    text: str


@dataclass(frozen=True)
class Post:
    document_id: uuid.UUID
    account: str
    at: datetime
    text: str


def cluster(vectors: np.ndarray, threshold: float = SIMILARITY) -> list[list[int]]:
    """Leader clustering: a statement joins the closest group whose centre it resembles. The
    centre keeps a long chain of small shifts from joining two different subjects."""
    unit = vectors / (np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-9)
    sums = np.zeros_like(unit)
    groups: list[list[int]] = []
    for i, vector in enumerate(unit):
        if groups:
            centres = sums[: len(groups)]
            scores = centres @ vector / (np.linalg.norm(centres, axis=1) + 1e-9)
            best = int(np.argmax(scores))
            if scores[best] >= threshold:
                groups[best].append(i)
                sums[best] += vector
                continue
        sums[len(groups)] = vector
        groups.append([i])
    return groups


def _shingles(text: str) -> frozenset[str]:
    clean = re.sub(r"https?://\S+|[@#]\S+|\W+", " ", text.lower()).strip()
    return frozenset(clean[i : i + 5] for i in range(max(1, len(clean) - 4)))


def near_identical(posts: Sequence[Post]) -> list[list[Post]]:
    """Groups of posts by several accounts, almost the same words, within a few hours."""
    ordered = sorted((p for p in posts if len(p.text) >= 40), key=lambda p: p.at)
    shingles = [_shingles(p.text) for p in ordered]
    used: set[int] = set()
    out = []
    for i, first in enumerate(ordered):
        if i in used:
            continue
        group = [i]
        for j in range(i + 1, len(ordered)):
            if ordered[j].at - first.at > POSTS_WINDOW:
                break
            common = len(shingles[i] & shingles[j]) / len(shingles[i] | shingles[j])
            if j not in used and common >= POSTS_SIMILARITY:
                group.append(j)
        if len({ordered[g].account for g in group}) >= MIN_ACCOUNTS:
            used.update(group)
            out.append([ordered[g] for g in group])
    return out


def _title(members: Sequence[Statement], vectors: np.ndarray) -> str:
    """The words of the source closest to the centre, until a neutral title is written."""
    centre = vectors.mean(axis=0)
    scores = vectors @ centre / (np.linalg.norm(vectors, axis=1) * np.linalg.norm(centre) + 1e-9)
    return members[int(np.argmax(scores))].text[:300]


def compute(session: Session, now: datetime | None = None) -> dict[str, int]:
    """Recompute the narratives of the window. A title already written is kept."""
    now = now or datetime.now(UTC)
    since = now - WINDOW
    rows = session.execute(
        select(Claim, Document)
        .join(Document, Document.id == Claim.document_id)
        .where(
            Claim.embedding.is_not(None),
            Claim.extractor != "structured",
            Document.published_at >= since,
            Document.published_at <= now,
            Document.duplicate_of.is_(None),
            Document.injection_suspected.is_(False),
            Document.channel.not_in(SOCIAL),
        )
        .order_by(Document.published_at)
        .limit(MAX_CLAIMS)
    ).tuples()
    statements, vectors = [], []
    for claim, doc in rows:
        assert doc.published_at is not None and claim.embedding is not None
        statements.append(
            Statement(claim.id, doc.id, claim.event_id, doc.source_id, doc.origin_cluster_id,
                      doc.published_at, claim.quote or claim.text)
        )  # fmt: skip
        vectors.append(claim.embedding)
    kept: list[str] = []
    if statements:
        matrix = np.asarray(vectors, dtype=np.float32)
        for group in cluster(matrix):
            members = [statements[i] for i in group]
            sources = sorted({m.source for m in members})
            if (
                len(sources) < MIN_SOURCES
                or len(members) < MIN_CLAIMS
                or len({m.origin for m in members}) < MIN_ORIGINS
            ):
                continue
            # The first statement names the group: it stays the same while the group grows.
            kept.append(
                _store(session, f"n:{members[0].id}", _title(members, matrix[group]), sources,
                       claims=[m.id for m in members], documents=[m.document_id for m in members],
                       events=[m.event_id for m in members if m.event_id],
                       first=members[0].at, last=members[-1].at, coordination=None, now=now)
            )  # fmt: skip
    posts = [
        Post(
            d.id,
            str((d.meta or {}).get("author") or d.source_id),
            d.published_at,
            d.text or d.title,
        )
        for d in session.scalars(
            select(Document).where(Document.channel.in_(SOCIAL), Document.published_at >= since)
        )
        if d.published_at
    ]
    flagged = near_identical(posts)
    for group_posts in flagged:
        accounts = sorted({p.account for p in group_posts})
        minutes = int((group_posts[-1].at - group_posts[0].at).total_seconds() // 60)
        digest = hashlib.sha256(str(group_posts[0].document_id).encode()).hexdigest()[:24]
        kept.append(
            _store(session, f"p:{digest}", group_posts[0].text[:300], accounts, claims=[],
                   documents=[p.document_id for p in group_posts], events=[],
                   first=group_posts[0].at, last=group_posts[-1].at,
                   coordination={"posts": len(group_posts), "accounts": len(accounts),
                                 "minutes": minutes, "similarity": POSTS_SIMILARITY,
                                 "warning": WARNING},
                   now=now)
        )  # fmt: skip
    session.execute(
        delete(Narrative)
        .where(Narrative.last_at >= since, Narrative.key.not_in(kept))
        .execution_options(synchronize_session=False)
    )
    return {
        "statements": len(statements),
        "narratives": len(kept) - len(flagged),
        "post_groups": len(flagged),
    }


def _store(
    session: Session, key: str, title: str, sources: list[str], *, claims: list[uuid.UUID],
    documents: list[uuid.UUID], events: list[uuid.UUID], first: datetime, last: datetime,
    coordination: dict[str, Any] | None, now: datetime,
) -> str:  # fmt: skip
    values = {
        "claim_ids": claims, "document_ids": list(dict.fromkeys(documents)),
        "event_ids": list(dict.fromkeys(events)), "sources": sources, "coordination": coordination,
        "first_at": first, "last_at": last, "computed_at": now,
    }  # fmt: skip
    session.execute(
        insert(Narrative)
        .values(id=uuid.uuid4(), key=key, title=title, **values)
        .on_conflict_do_update(index_elements=["key"], set_=values)
    )
    return key


def untitled(session: Session, limit: int = 30) -> list[str]:
    """Widest narratives still named with the words of a source."""
    rows = session.execute(
        select(Narrative.id, Narrative.sources).where(
            Narrative.title_model.is_(None), Narrative.coordination.is_(None)
        )
    ).tuples()
    return [str(i) for i, _ in sorted(rows, key=lambda r: -len(r[1]))[:limit]]
