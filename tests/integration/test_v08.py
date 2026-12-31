"""A source rewrites an article: only its changed passages are indexed again, the answer that
cited it leaves the cache, and the claim whose sentence is gone is withdrawn, not erased."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
import redis
from sqlalchemy import select

from synoesis.agents.answer_cache import AnswerCache, elements
from synoesis.agents.router import route
from synoesis.core import changes
from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import (
    Chunk,
    Claim,
    Document,
    DocumentVersion,
    EpistemicStatus,
    Outbox,
    Source,
)
from synoesis.ingest.core.models import RawItem
from synoesis.processing.dedup import DedupIndex
from synoesis.processing.embeddings import HashingEmbedder
from synoesis.processing.injection import RegexDetector
from synoesis.processing.pipeline import Processor
from synoesis.processing.revision import retract
from synoesis.projections.changes import ChangeHandler
from tests.helpers import source

pytestmark = pytest.mark.integration
URL = "https://presse.example.org/v08/attaque"
KEPT = "Douze soldats ont été tués dans une attaque près de Tillabéri, a annoncé l'armée. "
GONE = "Le ministre de la Défense a accusé un groupe armé venu du Mali voisin. "
FILLER = "Les habitants de la région décrivent une nuit de combats et de coupures de courant. "
FIRST = KEPT + FILLER * 25 + GONE + FILLER * 3
SECOND = KEPT + FILLER * 25 + "Le ministère n'a pas commenté l'origine des assaillants. "
QUESTION = "Résume l'attaque de Tillabéri au Niger"


@pytest.fixture
def client(integration_settings: Settings) -> Iterator[Any]:
    # Database 15 of the same Redis: never the stream nor the answers of the platform.
    url = re.sub(r"/\d+$", "/15", integration_settings.redis_url)
    found = redis.Redis.from_url(url, decode_responses=True)
    assert found.connection_pool.connection_kwargs["db"] == 15
    keys = [changes.STREAM, *found.scan_iter("synoesis:answers:*")]
    found.delete(*keys)
    yield found
    found.delete(changes.STREAM, *found.scan_iter("synoesis:answers:*"))


def item(text: str) -> RawItem:
    return RawItem(
        source_id="v08-src", channel="rss", url=URL, title="Attaque près de Tillabéri", text=text,
        published_at=datetime.now(UTC), raw_ref="bronze/v08", sha256="0" * 64, language="fr",
        content_policy="allowed",
    )  # fmt: skip


def test_a_rewritten_article_updates_passages_claims_and_cache(client: Any) -> None:
    settings = source(id="v08-src", fulltext="allowed")
    processor = Processor(HashingEmbedder(), RegexDetector(), DedupIndex())
    with session_scope() as session:
        session.add(
            Source(id="v08-src", name="v08", kind="rss", status="active", schedule="1h", config={})
        )
        session.flush()
        processor.process(session, [item(FIRST)], settings)
        document = session.scalars(select(Document).where(Document.canonical_url == URL)).one()
        key = document.id
        passages = {c.text: c.id for c in document.chunks}
        assert len(passages) >= 2
        for quote in (KEPT.strip(), GONE.strip()):
            home = next(c for c in document.chunks if quote[:40] in c.text)
            session.add(
                Claim(
                    id=uuid.uuid4(), document_id=key, chunk_id=home.id, text=quote, quote=quote,
                    category="security", extractor="test",
                    epistemic_status=EpistemicStatus.reported_claim,
                )
            )  # fmt: skip

    cache = AnswerCache(client)
    found = elements(QUESTION, route(QUESTION), [], "v")
    response = {
        "flow": "research", "claims": [{"text": KEPT}], "events": [],
        "sources": [{"document_id": str(key), "source_id": "v08-src"}],
    }  # fmt: skip
    assert cache.store(QUESTION, found, response, ["rss"])
    assert cache.lookup(QUESTION, found) is not None

    with session_scope() as session:
        stats = processor.process(session, [item(SECOND)], settings)
        assert (stats.updated, stats.withdrawn) == (1, 1)

    with session_scope() as session:
        after = session.scalars(select(Chunk).where(Chunk.document_id == key)).all()
        same = [c for c in after if passages.get(c.text) == c.id]
        assert same and len(same) < len(after)  # the unchanged passages were not written again
        assert all(c.embedding for c in after)
        claims = {
            c.quote: c for c in session.scalars(select(Claim).where(Claim.document_id == key))
        }
        assert claims[KEPT.strip()].withdrawn_at is None and claims[KEPT.strip()].chunk_id
        assert claims[GONE.strip()].withdrawn_at is not None
        version = session.scalars(
            select(DocumentVersion).where(DocumentVersion.document_id == key)
        ).one()
        assert GONE.strip() in version.diff["removed"]
        assert version.body == FIRST.strip()

    assert _follow(client, cache) >= 2
    assert cache.lookup(QUESTION, found) is None

    cache.store(QUESTION, found, response, ["rss"])
    with session_scope() as session:
        document = session.get(Document, key)
        assert document is not None
        assert retract(session, document, "page supprimée par la source") == 1
    _follow(client, cache)
    assert cache.lookup(QUESTION, found) is None
    with session_scope() as session:
        left = session.scalars(
            select(Outbox).where(Outbox.processed_at.is_(None), Outbox.aggregate_id == str(key))
        ).all()
        assert left  # the index still has to take the article away
        assert not [r for r in left if r.event_type in changes.CHANGES]


def _follow(client: Any, cache: AnswerCache) -> int:
    with session_scope() as session:
        changes.relay(session, client)
    return changes.consume(client, ChangeHandler(cache))
