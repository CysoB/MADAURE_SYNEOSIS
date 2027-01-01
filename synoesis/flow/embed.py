"""The « embed » stage: passages get their vector and the verdict of the injection model, then
the article enters the index. What the collection used to do under the heavy lock."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, case, exists, func, select
from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import Chunk, Document
from synoesis.core.outbox import DOCUMENT_INDEXED, enqueue
from synoesis.enrich.pipeline import FRESH
from synoesis.processing.embeddings import Embedder, embedder_from_settings
from synoesis.processing.injection import InjectionDetector, build_detector

log = logging.getLogger(__name__)


def to_embed() -> Select[Document]:
    return select(Document).where(
        Document.hold.is_(None),
        exists().where(Chunk.document_id == Document.id, Chunk.embedding.is_(None)),
    )


def pending_embed(session: Session, limit: int) -> list[Document]:
    moment = func.coalesce(Document.published_at, Document.collected_at)
    fresh = moment >= datetime.now(UTC) - FRESH
    query = to_embed().order_by(case((fresh, 0), else_=1), Document.priority.desc(), moment.desc())
    return list(session.scalars(query.limit(limit)))


class EmbedStage:
    def __init__(
        self, settings: Settings, embedder: Embedder | None = None,
        detector: InjectionDetector | None = None,
    ) -> None:  # fmt: skip
        self.settings = settings
        self.embedder = embedder or embedder_from_settings(settings)
        self._detector = detector

    @property
    def detector(self) -> InjectionDetector:
        if self._detector is None:
            s = self.settings
            self._detector = build_detector(
                s.prompt_guard_enabled, s.prompt_guard_model, s.injection_threshold,
                s.hf_token.get_secret_value(),
            )  # fmt: skip
        return self._detector

    def run(
        self, ids: list[uuid.UUID], pause: Callable[[], object] = lambda: None
    ) -> dict[str, int]:
        """One batch: the models first, without a transaction, then one short write."""
        with session_scope(readonly=True) as session:
            rows = session.execute(
                select(Chunk.id, Chunk.document_id, Chunk.text).where(
                    Chunk.document_id.in_(ids), Chunk.embedding.is_(None)
                )
            ).all()
        verdicts: dict[uuid.UUID, Any] = {}
        for chunk_id, _, body in rows:
            pause()
            verdicts[chunk_id] = self.detector.scan(body)
        vectors = self.embedder.embed([r.text for r in rows])
        flagged = 0
        with session_scope() as session:
            chunks = {
                c.id: c for c in session.scalars(select(Chunk).where(Chunk.id.in_(list(verdicts))))
            }
            documents = {
                d.id: d for d in session.scalars(select(Document).where(Document.id.in_(ids)))
            }
            for (chunk_id, document_id, body), vector in zip(rows, vectors, strict=True):
                chunk, document = chunks.get(chunk_id), documents.get(document_id)
                if chunk is None or document is None or chunk.text != body:
                    continue  # changed meanwhile: its new passages come back in the queue
                verdict = verdicts[chunk_id]
                chunk.embedding, chunk.embedding_model = vector, self.embedder.model_name
                chunk.injection_suspected = chunk.injection_suspected or verdict.suspected
                chunk.injection_score = max(chunk.injection_score or 0.0, verdict.score)
                chunk.injection_detector = verdict.detector
                if verdict.suspected and not document.injection_suspected:
                    document.injection_suspected = True
                    document.injection_detector = verdict.detector
                    flagged += 1
                document.injection_score = max(document.injection_score or 0.0, verdict.score)
            for document_id in {r.document_id for r in rows}:
                enqueue(session, "document", str(document_id), DOCUMENT_INDEXED)
        return {"documents": len(ids), "passages": len(rows), "flagged": flagged}
