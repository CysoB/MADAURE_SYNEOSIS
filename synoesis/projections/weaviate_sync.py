"""Weaviate projection, fed by the outbox. Idempotent: object UUID = chunk id, and a
document's objects are replaced as a whole. Weaviate can be dropped and rebuilt from
PostgreSQL (embeddings are stored there)."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

import weaviate
from sqlalchemy import select
from sqlalchemy.orm import Session
from weaviate.classes.config import Configure, DataType, Property, Tokenization
from weaviate.classes.query import Filter

from synoesis.core.config import Settings
from synoesis.core.metrics import OUTBOX_PROCESSED
from synoesis.core.models import Chunk, Document, Source
from synoesis.core.outbox import DOCUMENT_INDEXED, OutboxEvent, enqueue
from synoesis.processing.segment import index_terms

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChunkObject:
    chunk_id: str
    vector: list[float]
    properties: dict[str, Any]


class OutboxStore(Protocol):
    def fetch_pending(self, limit: int = 100) -> list[OutboxEvent]: ...
    def mark_done(self, event_id: int) -> None: ...
    def mark_failed(self, event_id: int, error: str) -> None: ...


class ChunkReader(Protocol):
    def objects_for_document(self, document_id: str) -> list[ChunkObject] | None: ...


class VectorIndex(Protocol):
    def replace_document(self, document_id: str, objects: list[ChunkObject]) -> None: ...
    def delete_ids(self, chunk_ids: list[str]) -> None: ...
    def chunk_ids(self) -> set[str]: ...


# --- PostgreSQL side ------------------------------------------------------------------


class SqlChunkReader:
    def __init__(self, session: Session) -> None:
        self.session = session

    def objects_for_document(self, document_id: str) -> list[ChunkObject] | None:
        row = self.session.execute(
            select(Document, Source.reliability)
            .join(Source, Source.id == Document.source_id)
            .where(Document.id == uuid.UUID(document_id))
        ).first()
        if row is None or row[0].retracted_at is not None:
            return None
        document, reliability = row
        chunks = self.session.scalars(
            select(Chunk).where(Chunk.document_id == document.id).order_by(Chunk.ordinal)
        ).all()
        ref_date = document.published_at or document.event_time or document.collected_at
        base = {
            "document_id": str(document.id),
            "title": document.title,
            "url": document.url,
            "source_id": document.source_id,
            "channel": document.channel,
            "language": document.language or "und",
            "countries": document.countries or [],
            "ref_date": ref_date,
            "collected_at": document.collected_at,
            "injection_suspected": document.injection_suspected,
            "origin_cluster_id": str(document.origin_cluster_id),
            "reliability": reliability,
            "epistemic_status": document.epistemic_status.value,
        }
        if document.published_at:
            base["published_at"] = document.published_at
        if document.event_time:
            base["event_time"] = document.event_time
        translated = translated_text(document.meta or {})
        return [
            ChunkObject(
                str(c.id),
                list(c.embedding or []),
                {
                    **base,
                    "text": c.text,
                    SEARCH_FIELD: index_terms(f"{document.title}\n{c.text}"),
                    TRANSLATED_FIELD: translated,
                    "ordinal": c.ordinal,
                    "injection_suspected": document.injection_suspected or c.injection_suspected,
                },
            )
            for c in chunks
            if c.embedding
        ]


def all_indexable_chunk_ids(session: Session) -> dict[str, str]:
    """chunk_id -> document_id for every chunk that should be in the projection."""
    rows = session.execute(
        select(Chunk.id, Chunk.document_id)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.embedding.is_not(None), Document.retracted_at.is_(None))
    )
    return {str(c): str(d) for c, d in rows}


# --- Weaviate side ----------------------------------------------------------------------

# Words of the languages BM25 cannot split or inflect (Arabic, Chinese, Japanese, Korean,
# Cyrillic); empty for the others.
SEARCH_FIELD = "search_ar"
# Title and first sentences in French and English: a question finds a text it cannot read.
TRANSLATED_FIELD = "translated"


def translated_text(meta: dict[str, Any]) -> str:
    found = (meta.get("translations") or {}).values()
    return "\n".join(
        f"{t.get('title') or ''}\n{t.get('summary') or ''}".strip()
        for t in found
        if isinstance(t, dict) and t.get("status", "ok") == "ok"
    )


_TEXT = [
    ("text", Tokenization.WORD),
    ("title", Tokenization.WORD),
    (SEARCH_FIELD, Tokenization.WORD),
    (TRANSLATED_FIELD, Tokenization.WORD),
]
_KEYWORDS = [
    "document_id",
    "url",
    "source_id",
    "channel",
    "language",
    "origin_cluster_id",
    "reliability",
    "epistemic_status",
]


def connect_weaviate(settings: Settings) -> weaviate.WeaviateClient:
    return weaviate.connect_to_local(
        host=settings.weaviate_host,
        port=settings.weaviate_http_port,
        grpc_port=settings.weaviate_grpc_port,
    )


def ensure_collection(client: weaviate.WeaviateClient, name: str) -> None:
    if client.collections.exists(name):
        collection = client.collections.get(name)
        known = {p.name for p in collection.config.get().properties}
        for field in (SEARCH_FIELD, TRANSLATED_FIELD):
            if field not in known:
                collection.config.add_property(
                    Property(name=field, data_type=DataType.TEXT, tokenization=Tokenization.WORD)
                )
        return
    properties = [Property(name=n, data_type=DataType.TEXT, tokenization=t) for n, t in _TEXT]
    properties += [
        Property(
            name=n,
            data_type=DataType.TEXT,
            tokenization=Tokenization.FIELD,
            skip_vectorization=True,
        )
        for n in _KEYWORDS
    ]
    properties += [
        Property(name="countries", data_type=DataType.TEXT_ARRAY, tokenization=Tokenization.FIELD),
        Property(name="ordinal", data_type=DataType.INT),
        Property(name="injection_suspected", data_type=DataType.BOOL),
        *(
            Property(name=n, data_type=DataType.DATE)
            for n in ("ref_date", "published_at", "event_time", "collected_at")
        ),
    ]
    client.collections.create(
        name, properties=properties, vector_config=Configure.Vectors.self_provided()
    )
    log.info("created Weaviate collection %s", name)


class WeaviateChunkIndex:
    def __init__(self, client: weaviate.WeaviateClient, collection: str) -> None:
        ensure_collection(client, collection)
        self.collection = client.collections.get(collection)

    def replace_document(self, document_id: str, objects: list[ChunkObject]) -> None:
        response = self.collection.query.fetch_objects(
            filters=Filter.by_property("document_id").equal(document_id),
            limit=1000,
            return_properties=[],
        )
        stale = {str(o.uuid) for o in response.objects} - {o.chunk_id for o in objects}
        if stale:
            self.delete_ids(sorted(stale))
        if objects:
            from weaviate.classes.data import DataObject

            result = self.collection.data.insert_many(
                [
                    DataObject(properties=o.properties, uuid=o.chunk_id, vector=o.vector)
                    for o in objects
                ]
            )
            if result.has_errors:
                raise RuntimeError(f"Weaviate insert errors: {list(result.errors.values())[:3]}")

    def delete_ids(self, chunk_ids: list[str]) -> None:
        for start in range(0, len(chunk_ids), 500):
            self.collection.data.delete_many(
                where=Filter.by_id().contains_any(chunk_ids[start : start + 500])
            )

    def chunk_ids(self) -> set[str]:
        return {str(o.uuid) for o in self.collection.iterator(return_properties=[])}


# --- Consumer -------------------------------------------------------------------------------


class ProjectionConsumer:
    def __init__(self, outbox: OutboxStore, reader: ChunkReader, index: VectorIndex) -> None:
        self.outbox = outbox
        self.reader = reader
        self.index = index

    def run_once(self, limit: int = 100) -> int:
        processed = 0
        for event in self.outbox.fetch_pending(limit):
            try:
                if event.event_type == DOCUMENT_INDEXED:
                    objects = self.reader.objects_for_document(event.aggregate_id)
                    self.index.replace_document(event.aggregate_id, objects or [])
                self.outbox.mark_done(event.id)
                OUTBOX_PROCESSED.labels("ok").inc()
                processed += 1
            except Exception as exc:
                log.exception("outbox event %s failed", event.id)
                self.outbox.mark_failed(event.id, f"{type(exc).__name__}: {exc}")
                OUTBOX_PROCESSED.labels("error").inc()
        return processed


def reconcile(session: Session, index: VectorIndex) -> dict[str, int]:
    """Compare PostgreSQL and the projection; re-enqueue missing documents, delete extras."""
    expected = all_indexable_chunk_ids(session)
    actual = index.chunk_ids()
    missing_docs = {expected[c] for c in set(expected) - actual}
    extra = sorted(actual - set(expected))
    for document_id in missing_docs:
        enqueue(session, "document", document_id, DOCUMENT_INDEXED, {"reason": "reconcile"})
    if extra:
        # Read again: a document indexed while the two lists were read is not in excess.
        session.expire_all()
        now = all_indexable_chunk_ids(session)
        extra = [c for c in extra if c not in now]
        index.delete_ids(extra)
    return {
        "expected": len(expected),
        "indexed": len(actual),
        "requeued_documents": len(missing_docs),
        "deleted": len(extra),
    }


def drain_outbox(settings: Settings) -> int:
    """Process the outbox until no event succeeds any more. Returns processed events."""
    from synoesis.core.db import session_scope
    from synoesis.core.outbox import SqlOutboxStore

    client = connect_weaviate(settings)
    try:
        index = WeaviateChunkIndex(client, settings.weaviate_collection)
        total, seen = 0, set[int]()
        while True:
            with session_scope() as session:
                done = ProjectionConsumer(
                    SqlOutboxStore(session, seen=seen), SqlChunkReader(session), index
                ).run_once()
            total += done
            if done == 0:
                return total
    finally:
        client.close()


def reconcile_projection(settings: Settings) -> dict[str, int]:
    from synoesis.core.db import session_scope

    client = connect_weaviate(settings)
    try:
        with session_scope() as session:
            return reconcile(session, WeaviateChunkIndex(client, settings.weaviate_collection))
    finally:
        client.close()
