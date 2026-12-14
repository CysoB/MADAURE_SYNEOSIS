"""Revise the operational category with the current lexical rules.

The first lexical label stays on `lexical_category`. Each change is an EventUpdate.
The language-model label is not overwritten. A disagreement marks the event uncertain.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.core.models import Event, EventUpdate
from synoesis.llm.fake import guess_category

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
