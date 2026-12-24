"""Queue and replay against a real database: a refusal never closes a document."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import Document, LLMTask, ProcessingStep, Source
from synoesis.enrich.backlog import enqueue_backlog, progress
from synoesis.llm.provider import ProviderUnavailable
from synoesis.llm.queue import BACKLOG, run_queue

pytestmark = pytest.mark.integration


@pytest.fixture
def refused_document(integration_settings: Settings) -> uuid.UUID:
    with session_scope() as session:
        if session.get(Source, "v05-src") is None:
            session.add(
                Source(
                    id="v05-src", name="v05", kind="rss", status="active", schedule="1h", config={}
                )
            )
            session.flush()
        doc = Document(
            source_id="v05-src",
            url=f"https://example.org/{uuid.uuid4()}",
            canonical_url=f"https://example.org/{uuid.uuid4()}",
            title="Protest in Algiers",
            channel="rss",
            raw_ref="bronze/x",
            raw_sha256="0" * 64,
            content_hash=uuid.uuid4().hex,
            published_at=datetime.now(UTC) - timedelta(days=200),
            collected_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            content_policy="excerpt",
            origin_cluster_id=uuid.uuid4(),
        )
        session.add(doc)
        session.flush()
        session.add(
            ProcessingStep(
                document_id=doc.id,
                step="claims",
                fingerprint="old",
                detail={"rejected": "groq: 429"},
            )
        )
        return doc.id


def test_backlog_is_queued_once_and_a_refusal_keeps_it_open(refused_document: uuid.UUID) -> None:
    ref = str(refused_document)
    with session_scope() as session:
        assert enqueue_backlog(session)["queued"] >= 1
    with session_scope() as session:
        assert enqueue_backlog(session)["queued"] == 0, "enqueuing twice adds nothing"
        task = session.scalars(select(LLMTask).where(LLMTask.ref == ref)).one()
        assert (task.priority, task.status) == (BACKLOG, "pending")

    until = datetime.now(UTC) + timedelta(hours=1)

    def refuse(tasks):  # type: ignore[no-untyped-def]
        raise ProviderUnavailable("429", until)

    stats = run_queue({"claims": refuse}, 10)
    assert stats.done == 0 and stats.deferred >= 1
    with session_scope() as session:
        task = session.scalars(select(LLMTask).where(LLMTask.ref == ref)).one()
        assert (task.status, task.attempts) == ("pending", 0)
        assert task.not_before == until
        mark = session.get(ProcessingStep, (refused_document, "claims"))
        assert mark is not None and mark.detail["rejected"].startswith("groq:")
        assert progress(session)["done"] == 0
        task.not_before = None
        session.query(LLMTask).filter(LLMTask.ref != ref).delete()

    stats = run_queue({"claims": lambda tasks: [t.id for t in tasks]}, 10)
    assert stats.done == 1
    with session_scope() as session:
        assert progress(session)["done"] == 1
        assert session.scalar(select(func.count()).select_from(LLMTask)) == 1
