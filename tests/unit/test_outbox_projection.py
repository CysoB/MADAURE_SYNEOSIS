"""Outbox consumer idempotence (Weaviate replaced by an in-memory double)."""

from __future__ import annotations

from synoesis.core.outbox import DOCUMENT_INDEXED, OutboxEvent
from synoesis.projections.weaviate_sync import ChunkObject, ProjectionConsumer


class MemoryOutbox:
    def __init__(self, events: list[OutboxEvent]) -> None:
        self.pending = list(events)
        self.done: list[int] = []

    def fetch_pending(self, limit: int = 100) -> list[OutboxEvent]:
        return self.pending[:limit]

    def mark_done(self, event_id: int) -> None:
        self.done.append(event_id)
        self.pending = [e for e in self.pending if e.id != event_id]

    def mark_failed(self, event_id: int, error: str) -> None:
        raise AssertionError(error)


class MemoryIndex:
    def __init__(self) -> None:
        self.objects: dict[str, dict[str, object]] = {}

    def replace_document(self, document_id: str, objects: list[ChunkObject]) -> None:
        keep = {o.chunk_id for o in objects}
        for cid in [c for c, p in self.objects.items() if p["document_id"] == document_id]:
            if cid not in keep:
                del self.objects[cid]
        for o in objects:
            self.objects[o.chunk_id] = o.properties  # upsert keyed by chunk id

    def delete_ids(self, chunk_ids: list[str]) -> None:
        for cid in chunk_ids:
            self.objects.pop(cid, None)

    def chunk_ids(self) -> set[str]:
        return set(self.objects)


class Reader:
    def __init__(self, chunks: dict[str, list[str]]) -> None:
        self.chunks = chunks

    def objects_for_document(self, document_id: str) -> list[ChunkObject] | None:
        ids = self.chunks.get(document_id)
        if ids is None:
            return None
        return [ChunkObject(cid, [0.1], {"document_id": document_id, "text": cid}) for cid in ids]


def event(event_id: int, doc: str) -> OutboxEvent:
    return OutboxEvent(event_id, DOCUMENT_INDEXED, doc, {})


def test_same_event_twice_yields_one_object() -> None:
    index, reader = MemoryIndex(), Reader({"d1": ["c1"]})
    outbox = MemoryOutbox([event(1, "d1"), event(2, "d1")])  # duplicate delivery
    assert ProjectionConsumer(outbox, reader, index).run_once() == 2
    # Re-delivery after a crash before mark_done: still one object.
    ProjectionConsumer(MemoryOutbox([event(1, "d1")]), reader, index).run_once()
    assert index.chunk_ids() == {"c1"}


def test_update_replaces_stale_chunks_and_deleted_documents_disappear() -> None:
    index = MemoryIndex()
    ProjectionConsumer(
        MemoryOutbox([event(1, "d1")]), Reader({"d1": ["c1", "c2"]}), index
    ).run_once()
    ProjectionConsumer(MemoryOutbox([event(2, "d1")]), Reader({"d1": ["c3"]}), index).run_once()
    assert index.chunk_ids() == {"c3"}
    ProjectionConsumer(MemoryOutbox([event(3, "d1")]), Reader({}), index).run_once()
    assert index.chunk_ids() == set()
