"""Links retrieved chunks to the events their claims were attached to (R4), so that T1
can tell the model and the analyst how independently confirmed each piece of evidence is."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.agents.schemas import Citation, EventEvidence
from synoesis.core.models import Claim, Event

EventLookup = Callable[[list[str]], dict[str, EventEvidence]]


def event_index(session: Session, chunk_ids: list[str]) -> dict[str, EventEvidence]:
    """chunk_id -> event (template without chunk_ids) for chunks that produced claims."""
    ids = []
    for cid in chunk_ids:
        try:
            ids.append(uuid.UUID(cid))
        except ValueError:
            continue
    if not ids:
        return {}
    rows = session.execute(
        select(Claim.chunk_id, Event)
        .join(Event, Event.id == Claim.event_id)
        .where(Claim.chunk_id.in_(ids), Claim.withdrawn_at.is_(None))
        .order_by(Event.independent_origins.desc())
    ).all()
    index: dict[str, EventEvidence] = {}
    for chunk_id, event in rows:
        index.setdefault(
            str(chunk_id),
            EventEvidence(
                event_id=str(event.id),
                title=event.title,
                category=event.category,
                confirmation_level=event.confirmation_level,
                independent_origins=event.independent_origins,
                contradiction_count=event.contradiction_count,
                chunk_ids=[],
            ),
        )
    return index


def group_by_event(sources: list[Citation], index: dict[str, EventEvidence]) -> list[EventEvidence]:
    groups: dict[str, EventEvidence] = {}
    for citation in sources:
        ref = index.get(citation.chunk_id)
        if ref is None:
            continue
        group = groups.setdefault(ref.event_id, ref.model_copy(update={"chunk_ids": []}))
        group.chunk_ids.append(citation.chunk_id)
    return sorted(groups.values(), key=lambda g: -g.independent_origins)


def chunk_notes(index: dict[str, EventEvidence]) -> dict[str, dict[str, str]]:
    """Chunk attributes added to the context (system-computed, not source content)."""
    return {
        cid: {"event": ref.title[:120], "confirmation": ref.confirmation_level}
        for cid, ref in index.items()
    }
