"""Revise the operational category with the current lexical rules.

The first lexical label stays on `lexical_category`. Each change is an EventUpdate.
The language-model label is not overwritten. A disagreement marks the event uncertain.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.analysis.classifier import classify_events
from synoesis.core.config import Settings
from synoesis.core.models import Claim, Event, EventUpdate
from synoesis.llm.fake import guess_category
from synoesis.processing.embeddings import Embedder

VERSION = "taxonomy-v3"


def revise_lexical(session: Session) -> dict[str, int]:
    changed = 0
    uncertain = 0
    kept = 0
    now = datetime.now(UTC)
    for event in session.scalars(select(Event)):
        if not event.lexical_category:
            event.lexical_category = event.category
        text = f"{event.title or ''} {event.description or ''}"
        proposed = guess_category(text)
        if event.llm_category and event.llm_category != proposed:
            event.category_status = "uncertain"
            uncertain += 1
        elif event.category_status != "validated":
            event.category_status = "automatic"
        if proposed == event.category:
            kept += 1
            continue
        if event.prior_category is None:
            event.prior_category = event.category
        session.add(
            EventUpdate(
                event_id=event.id,
                kind="reclassified",
                at=now,
                detail={
                    "version": VERSION,
                    "from": event.category,
                    "to": proposed,
                    "lexical_kept": event.lexical_category,
                },
            )
        )
        event.category = proposed
        changed += 1
    return {"changed": changed, "kept": kept, "uncertain": uncertain}


def reclassify_events(
    session: Session, settings: Settings, embedder: Embedder, limit: int | None = None
) -> dict[str, Any]:
    """Local classifier on every event. Where it is unsure, the category the language model
    gave to the claims comes back (the lexical revision had overwritten it)."""
    query = select(Event).order_by(Event.created_at.desc())
    events = list(session.scalars(query.limit(limit) if limit else query))
    votes = session.execute(
        select(Claim.event_id, Claim.category, func.max(Claim.model), func.count())
        .where(Claim.extractor == "llm", Claim.event_id.is_not(None), Claim.category.is_not(None))
        .group_by(Claim.event_id, Claim.category)
        .order_by(func.count())
    ).all()
    named = {event_id: (category, model) for event_id, category, model, _ in votes}
    for event in events:
        if event.llm_category is None and event.id in named and named[event.id][0] != "other":
            event.llm_category, event.category_model = named[event.id]
    before = Counter(e.category for e in events)
    stats = {"changed": 0, "kept": 0, "local": 0, "queued": 0}
    version = None
    for start in range(0, len(events), 256):
        part = classify_events(session, events[start : start + 256], settings, embedder)
        version = part.pop("version")
        for name, value in part.items():
            stats[name] += value
    after = Counter(e.category for e in events)
    return {
        **stats,
        "version": version,
        "events": len(events),
        "other_before": before["other"],
        "other_after": after["other"],
    }
