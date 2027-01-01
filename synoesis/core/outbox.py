"""Transactional outbox: rows are written in the same transaction as the data they describe,
then consumed by projection workers (Weaviate for documents, Neo4j for the graph)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from synoesis.core.models import Outbox

DOCUMENT_INDEXED = "document.indexed"
GRAPH_CHANGED = "graph.changed"


@dataclass(frozen=True)
class OutboxEvent:
    id: int
    event_type: str
    aggregate_id: str
    payload: dict[str, Any]


def enqueue(
    session: Session,
    aggregate_type: str,
    aggregate_id: str,
    event_type: str,
    payload: dict[str, Any] | None = None,
) -> None:
    session.add(
        Outbox(
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            event_type=event_type,
            payload=payload or {},
        )
    )


class SqlOutboxStore:
    """Outbox reader for consumers. `fetch_pending` locks rows (SKIP LOCKED) so several
    consumers can run concurrently without double processing."""

    def __init__(
        self, session: Session, max_attempts: int = 5, seen: set[int] | None = None
    ) -> None:
        self.session = session
        # Shown once in one pass: what has just failed waits for the next one, or its five tries
        # would be spent in a few seconds of a breakdown.
        self.seen = seen
        self.max_attempts = max_attempts

    def fetch_pending(
        self, limit: int = 100, event_types: tuple[str, ...] = (DOCUMENT_INDEXED,)
    ) -> list[OutboxEvent]:
        rows = self.session.scalars(
            select(Outbox)
            .where(
                Outbox.processed_at.is_(None),
                Outbox.attempts < self.max_attempts,
                Outbox.event_type.in_(event_types),
                *([Outbox.id > max(self.seen)] if self.seen else []),
            )
            .order_by(Outbox.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        if self.seen is not None:
            self.seen.update(r.id for r in rows)
        return [OutboxEvent(r.id, r.event_type, r.aggregate_id, r.payload) for r in rows]

    def mark_done(self, event_id: int) -> None:
        self.session.execute(
            update(Outbox).where(Outbox.id == event_id).values(processed_at=datetime.now(UTC))
        )

    def mark_failed(self, event_id: int, error: str) -> None:
        self.session.execute(
            update(Outbox)
            .where(Outbox.id == event_id)
            .values(attempts=Outbox.attempts + 1, last_error=error[:2000])
        )
