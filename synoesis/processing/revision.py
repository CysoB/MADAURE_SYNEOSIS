"""A source changed or removed an article: what it said is kept, what is still said keeps its
passages and claims, what is no longer said is « retirée par la source »."""

from __future__ import annotations

import difflib
import re
import unicodedata
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from synoesis.core.changes import DOCUMENT_RETRACTED, DOCUMENT_UPDATED, tell
from synoesis.core.models import (
    Chunk,
    Claim,
    Document,
    DocumentVersion,
    EpistemicStatus,
    Event,
    EventUpdate,
    Mention,
)
from synoesis.core.outbox import DOCUMENT_INDEXED, enqueue
from synoesis.processing.facts import numbers

WITHDRAWN = "retirée par la source"
ALIKE = 0.85  # a corrected spelling is not a withdrawal
_SENTENCES = re.compile(r"(?<=[.!?؟。！？])\s*|\n+")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCES.split(text) if s.strip()]


def _plain(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.sub(r"[^\w\s]", " ", folded).split())


def difference(before: str, after: str, most: int = 20) -> dict[str, list[str]]:
    old, new = sentences(before), sentences(after)
    return {
        "removed": [s[:500] for s in old if s not in new][:most],
        "added": [s[:500] for s in new if s not in old][:most],
    }


def still_said(sentence: str, body: str) -> bool:
    """Is the sentence still there, word for word or nearly, with the same figures?"""
    wanted = _plain(sentence)
    if not wanted or wanted in _plain(body):
        return True
    for other in sentences(body):
        close = difflib.SequenceMatcher(None, wanted, _plain(other), autojunk=False).ratio()
        if close >= ALIKE and numbers(sentence) == numbers(other):
            return True
    return False


def keep_version(session: Session, document: Document, title: str, body: str) -> None:
    before = document.text or document.summary or ""
    session.add(
        DocumentVersion(
            id=uuid.uuid4(), document_id=document.id, replaced_at=datetime.now(UTC),
            content_hash=document.content_hash, title=document.title, body=before or None,
            diff=difference(f"{document.title}\n{before}", f"{title}\n{body}"),
        )
    )  # fmt: skip


def replace_chunks(
    session: Session, document: Document, texts: Sequence[str]
) -> tuple[dict[str, Chunk], list[uuid.UUID]]:
    """Passages that did not change stay as they are, with their vector. Returns them by text,
    and the ids of the others: their claims are detached first, not deleted with them."""
    rows = session.scalars(select(Chunk).where(Chunk.document_id == document.id)).all()
    wanted = set(texts)
    kept: dict[str, Chunk] = {}
    gone: list[uuid.UUID] = []
    for chunk in rows:
        if chunk.text in wanted and chunk.text not in kept:
            kept[chunk.text] = chunk
        else:
            gone.append(chunk.id)
    session.execute(update(Claim).where(Claim.chunk_id.in_(gone)).values(chunk_id=None))
    session.execute(update(Mention).where(Mention.chunk_id.in_(gone)).values(chunk_id=None))
    session.execute(delete(Chunk).where(Chunk.id.in_(gone)))
    session.expire(document, ["chunks"])
    return kept, gone


def withdraw(session: Session, claims: Sequence[Claim], why: str) -> int:
    """Downgrade only. The claim stays readable, out of every count and every answer."""
    now, touched = datetime.now(UTC), set()
    for claim in claims:
        if claim.withdrawn_at is not None:
            continue
        claim.withdrawn_at = now
        claim.epistemic_status = EpistemicStatus.hypothesis
        if claim.event_id:
            touched.add(claim.event_id)
            session.add(
                EventUpdate(
                    event_id=claim.event_id, kind="claim_withdrawn",
                    detail={"claim_id": str(claim.id), "reason": why},
                )
            )  # fmt: skip
    session.flush()
    from synoesis.enrich.pipeline import independence

    for event in session.scalars(select(Event).where(Event.id.in_(touched))):
        independence(session, event)
        event.updated_at = now
    return sum(c.withdrawn_at == now for c in claims)


def settle_claims(session: Session, document: Document) -> int:
    """After an update: each claim finds its passage again, or is withdrawn."""
    chunks = session.scalars(
        select(Chunk).where(Chunk.document_id == document.id).order_by(Chunk.ordinal)
    ).all()
    body = f"{document.title}\n{document.text or document.summary or ''}"
    lost = []
    loose = session.scalars(
        select(Claim).where(
            Claim.document_id == document.id, Claim.chunk_id.is_(None),
            Claim.withdrawn_at.is_(None),
        )
    ).all()  # fmt: skip
    for claim in loose:
        said = claim.quote or claim.text
        if not still_said(said, body):
            lost.append(claim)
            continue
        wanted = _plain(said)
        home = next((c for c in chunks if wanted in _plain(c.text)), chunks[0] if chunks else None)
        claim.chunk_id = home.id if home else None
    return withdraw(session, lost, WITHDRAWN)


def updated(session: Session, document: Document, gone: Sequence[uuid.UUID]) -> None:
    tell(session, DOCUMENT_UPDATED, document.id, {"chunks": [str(c) for c in gone][:200]})


def retract(session: Session, document: Document, why: str) -> int:
    """The page is gone at its source: nothing cites it any more, and it leaves the index."""
    if document.retracted_at is not None:
        return 0
    document.retracted_at = datetime.now(UTC)
    document.meta = {**(document.meta or {}), "retracted": why}
    claims = session.scalars(select(Claim).where(Claim.document_id == document.id)).all()
    n = withdraw(session, claims, why)
    enqueue(session, "document", str(document.id), DOCUMENT_INDEXED, {"reason": "retracted"})
    tell(session, DOCUMENT_RETRACTED, document.id, {"reason": why})
    return n
