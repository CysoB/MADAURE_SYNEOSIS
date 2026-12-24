"""Replay a source from its raw zone: same parsing, cleaning and enrichment, no request.

The connector runs unchanged behind a transport that serves the stored object instead of the
network, at the date it was collected, so provenance keys come out identical. An object older
than the one a document was built from never overwrites it: a replay adds no duplicate and
never goes back in time.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, time
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import Document, ProcessingStep, Source
from synoesis.core.outbox import DOCUMENT_INDEXED, enqueue
from synoesis.core.storage import ObjectStore
from synoesis.ingest.connectors.base import build_context
from synoesis.ingest.core.models import RawItem, SourceConfig
from synoesis.ingest.core.registry import build_connector
from synoesis.ingest.core.runner import config_from_row, google_news_config
from synoesis.processing.normalize import canonical_url
from synoesis.processing.pipeline import Processor, prepare

log = logging.getLogger(__name__)
STEPS = ("normalize", "entities", "claims")


@dataclass
class ReplayStats:
    objects: int = 0
    items: int = 0
    created: int = 0
    updated: int = 0
    refreshed: int = 0  # same text: language, countries and verdict computed again
    superseded: int = 0  # a more recent object already feeds the document
    unreadable: list[str] = field(default_factory=list)
    steps_reset: dict[str, int] = field(default_factory=dict)
    documents: list[uuid.UUID] = field(default_factory=list)


class _OneMessage:
    """Mailbox double holding a stored e-mail."""

    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    def fetch_new(self, folder: str, after_uid: int, limit: int) -> Iterator[tuple[int, bytes]]:
        yield after_uid + 1, self.raw

    def close(self) -> None:
        return None


def replay_items(
    cfg: SourceConfig, raw: bytes, collected_at: datetime, settings: Settings, store: ObjectStore
) -> list[RawItem]:
    """Items of one raw object, parsed by the source's own connector."""

    def serve(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":  # already checked when it was collected
            return httpx.Response(404)
        return httpx.Response(
            200, content=raw, headers={"content-type": "application/octet-stream"}
        )

    ctx = build_context(
        settings, store, transport=httpx.MockTransport(serve), sleep=lambda seconds: None
    )
    ctx.now = lambda: collected_at
    try:
        connector = build_connector(cfg, ctx, {})
        if cfg.kind == "imap_newsletter":
            connector.mailbox_factory = lambda: _OneMessage(raw)  # type: ignore[attr-defined]
        return list(connector.fetch(None))
    finally:
        ctx.http.close()


def _raw_objects(session: Session, source_id: str, since: datetime) -> list[Any]:
    """Objects that fed the documents of a source, oldest first, with their channel."""
    return list(
        session.execute(
            select(Document.raw_ref, Document.channel, func.min(Document.collected_at))
            .where(Document.source_id == source_id, Document.collected_at >= since)
            .group_by(Document.raw_ref, Document.channel)
            .order_by(func.min(Document.collected_at))
        )
    )


def replay(
    settings: Settings,
    store: ObjectStore,
    processor: Processor,
    source_id: str,
    since: datetime,
    steps: tuple[str, ...] = ("normalize",),
) -> ReplayStats:
    if unknown := set(steps) - set(STEPS):
        raise ValueError(f"unknown step(s): {', '.join(sorted(unknown))}")
    stats = ReplayStats()
    with session_scope() as session:
        row = session.get(Source, source_id)
        if row is None:
            raise ValueError(f"unknown source {source_id!r}")
        cfg = config_from_row(row)
        objects = _raw_objects(session, source_id, since)
    for raw_ref, channel, collected_at in objects:
        used = cfg
        if channel == "google_news" and cfg.kind != "google_news":
            used = google_news_config(cfg) or cfg
        try:
            items = replay_items(used, store.get(raw_ref), collected_at, settings, store)
        except Exception as exc:
            log.warning("replay of %s failed: %s", raw_ref, exc)
            stats.unreadable.append(f"{raw_ref}: {type(exc).__name__}")
            continue
        stats.objects += 1
        stats.items += len(items)
        if "normalize" in steps:
            with session_scope() as session:
                _normalize(session, processor, used, items, stats)
        with session_scope() as session:
            stats.documents += session.scalars(
                select(Document.id).where(
                    Document.source_id == source_id, Document.raw_ref == raw_ref
                )
            ).all()
    stats.documents = list(dict.fromkeys(stats.documents))
    with session_scope() as session:
        for step in ("entities", "claims"):
            if step in steps:
                stats.steps_reset[step] = _reset(session, stats.documents, step)
    return stats


def _normalize(
    session: Session,
    processor: Processor,
    cfg: SourceConfig,
    items: list[RawItem],
    stats: ReplayStats,
) -> None:
    fresh = []
    for item in items:
        existing = session.scalar(
            select(Document).where(Document.canonical_url == canonical_url(item.url)).limit(1)
        )
        if existing is None:
            fresh.append(item)
            continue
        if existing.raw_ref != item.raw_ref:
            stats.superseded += 1
            continue
        prepared = prepare(item, cfg, processor.detector)
        if prepared.content_hash != existing.content_hash:
            fresh.append(item)
            continue
        existing.language, existing.countries = prepared.language, prepared.countries
        existing.published_at = item.published_at or existing.published_at
        existing.connector_version = item.connector_version
        existing.sanitize_report = prepared.sanitize_report
        # A replay may raise an injection verdict; clearing one stays a human decision.
        existing.injection_suspected = existing.injection_suspected or prepared.injection_suspected
        enqueue(session, "document", str(existing.id), DOCUMENT_INDEXED, {"reason": "replay"})
        stats.refreshed += 1
    if fresh:
        done = processor.process(session, fresh, cfg)
        stats.created += done.new
        stats.updated += done.updated


def _reset(session: Session, documents: list[uuid.UUID], step: str) -> int:
    """Reopen a step for these documents. Extractions come back from the cache when neither
    the text nor the prompt changed, so replaying costs no model call then."""
    from synoesis.llm.queue import BACKLOG, enqueue_tasks

    count = 0
    for doc_id in documents:
        if (mark := session.get(ProcessingStep, (doc_id, step))) is not None:
            session.delete(mark)
            count += 1
    if step == "claims":
        enqueue_tasks(session, "claims", [str(d) for d in documents], BACKLOG, {"origin": "replay"})
    return count


def parse_since(value: str) -> datetime:
    return datetime.combine(datetime.fromisoformat(value).date(), time.min, tzinfo=UTC)
