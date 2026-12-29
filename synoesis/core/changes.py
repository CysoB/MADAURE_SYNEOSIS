"""What changed, told to whatever was built from it.

The changes are written in the outbox with the data they describe, relayed to a Redis stream,
then read by one consumer: it indexes the changed passages again, drops the answers of the
cache that relied on them and corrects the briefs. Postgres stays the only truth: a stream
that is lost costs a cached answer kept until the end of its time, never a data."""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from synoesis.core.models import Claim, Outbox, Source

log = logging.getLogger(__name__)
DOCUMENT_UPDATED = "document.updated"
DOCUMENT_RETRACTED = "document.retracted"
CLAIM_STATUS = "claim.status_changed"
ENTITY_MERGED = "entity.merged"
ENTITY_SPLIT = "entity.split"
SOURCE_STATUS = "source.status_changed"
TRANSLATION_UPDATED = "translation.updated"
MODEL_VERSION = "model.version_changed"
CHANGES = (
    DOCUMENT_UPDATED, DOCUMENT_RETRACTED, CLAIM_STATUS, ENTITY_MERGED, ENTITY_SPLIT,
    SOURCE_STATUS, TRANSLATION_UPDATED, MODEL_VERSION,
)  # fmt: skip
STREAM = "synoesis:changes"
GROUP = "projections"
KEPT = 20_000  # changes kept in the stream, read or not
TRIES = 5
RETRY_AFTER_MS = 60_000


def tell(
    session: Session, kind: str, identifier: object, payload: dict[str, Any] | None = None
) -> None:
    session.add(
        Outbox(
            aggregate_type=kind.split(".")[0], aggregate_id=str(identifier)[:64],
            event_type=kind, payload=payload or {},
        )
    )  # fmt: skip


@event.listens_for(Session, "before_flush")
def _watch(session: Session, *_: Any) -> None:
    """A status changed anywhere in the code is told, without each caller thinking of it."""
    for row in list(session.dirty):
        if isinstance(row, Source):
            history = inspect(row).attrs.status.history
            if history.has_changes() and history.deleted and history.deleted[0] != row.status:
                tell(session, SOURCE_STATUS, row.id, {"from": history.deleted[0], "to": row.status})
        elif isinstance(row, Claim):
            state = inspect(row).attrs
            changed = state.epistemic_status.history.has_changes()
            if changed or state.withdrawn_at.history.has_changes():
                tell(
                    session, CLAIM_STATUS, row.id,
                    {
                        "document_id": str(row.document_id),
                        "event_id": str(row.event_id) if row.event_id else None,
                        "withdrawn": row.withdrawn_at is not None,
                    },
                )  # fmt: skip


def relay(session: Session, client: Any, limit: int = 500) -> int:
    """From the outbox to the stream, in order. A row is done once the stream has it."""
    from synoesis.core.outbox import SqlOutboxStore

    store = SqlOutboxStore(session)
    rows = store.fetch_pending(limit, CHANGES)
    for row in rows:
        client.xadd(
            STREAM,
            {"kind": row.event_type, "id": row.aggregate_id, "payload": json.dumps(row.payload)},
            maxlen=KEPT, approximate=True,
        )  # fmt: skip
        store.mark_done(row.id)
    return len(rows)


def ensure_group(client: Any) -> None:
    import redis

    try:
        client.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    except redis.ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def consume(client: Any, handle: Any, name: str = "worker", limit: int = 200) -> int:
    """Reads new changes, and those a crash left unfinished. A change that keeps failing is
    given up after `TRIES`, and said in the log."""
    ensure_group(client)
    tried = {
        row["message_id"]: row["times_delivered"]
        for row in client.xpending_range(STREAM, GROUP, "-", "+", limit)
    }
    _, late, *_ = client.xautoclaim(STREAM, GROUP, name, RETRY_AFTER_MS, count=limit)
    fresh = client.xreadgroup(GROUP, name, {STREAM: ">"}, count=limit) or []
    done = 0
    for key, body in [*late, *(row for _, rows in fresh for row in rows)]:
        if not body:  # already cut from the stream
            client.xack(STREAM, GROUP, key)
            continue
        try:
            handle(body["kind"], body["id"], json.loads(body.get("payload") or "{}"))
        except Exception as exc:
            log.warning("change %s %s failed: %s", body.get("kind"), key, type(exc).__name__)
            if tried.get(key, 0) < TRIES:
                continue
            log.error("change %s given up after %d tries", key, TRIES)
        client.xack(STREAM, GROUP, key)
        done += 1
    return done
