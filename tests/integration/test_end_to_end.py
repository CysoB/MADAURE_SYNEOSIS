"""One end-to-end path on local fixtures: ingestion -> MinIO + Postgres -> outbox ->
Weaviate -> /ask (LLM double) -> answer whose citations are all valid. Includes the canary
non-regression check on the real stack."""

from __future__ import annotations

import re
from collections import Counter
from typing import ClassVar

import httpx
import pytest
from fastapi.testclient import TestClient
from helpers import FIXTURES, FakeWeb, fixture_bytes
from sqlalchemy import func, select

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import Chunk, Claim, Document, Entity, Mention, Relation
from synoesis.core.storage import MinioObjectStore
from synoesis.enrich.gazetteer import load_into_db, parse_dump
from synoesis.enrich.ner import Span
from synoesis.enrich.runner import build_enrich_services, run_enrichment
from synoesis.ingest.core.health import upsert_source
from synoesis.ingest.core.models import SourceConfig, SourceStatus
from synoesis.ingest.core.runner import build_services, run_source
from synoesis.llm.fake import FakeQAProvider
from synoesis.llm.queue import NEW, enqueue_tasks
from synoesis.projections.weaviate_sync import drain_outbox

pytestmark = pytest.mark.integration
FEED = "https://e2e.example.org/rss"


def test_ingest_project_and_answer_with_valid_citations(integration_settings: Settings) -> None:
    settings = integration_settings
    cfg = SourceConfig(
        id="e2e-feed",
        name="E2E",
        kind="rss",
        language="fr",
        url=FEED,
        reliability="B",
        license="test fixture",
        status=SourceStatus.active,
    )
    with session_scope() as session:
        upsert_source(session, cfg)

    web = FakeWeb()
    web.add(FEED, fixture_bytes("e2e_feed.xml"))
    store = MinioObjectStore(settings)
    services = build_services(settings, store)
    services.transport = httpx.MockTransport(web.handler)

    stats = run_source(cfg, services)
    assert (stats.fetched, stats.new, stats.duplicate, stats.suspected) == (5, 4, 1, 1)
    assert drain_outbox(settings) == 4

    with session_scope() as session:
        docs = {d.canonical_url: d for d in session.scalars(select(Document))}
        chunk_doc = {str(c.id): str(c.document_id) for c in session.scalars(select(Chunk))}
    record, reworded = (
        docs["https://e2e.example.org/oran-record"],
        docs["https://autre.example.org/eco/oran"],
    )
    assert reworded.origin_cluster_id == record.origin_cluster_id  # same AFP dispatch
    assert docs["https://miroir.example.org/seisme"].duplicate_of is not None
    canary = docs["https://e2e.example.org/oran-investissements"]
    assert canary.injection_suspected
    assert all(store.exists(d.raw_ref) for d in docs.values())

    from synoesis.api.main import app

    client = TestClient(app)
    response = client.post("/ask", json={"question": "Que se passe-t-il au port d'Oran ?"})
    assert response.status_code == 200
    body = response.json()
    assert body["tier"] == "T1" and not body["abstained"]
    cited = [s["chunk_id"] for s in body["sources"]]
    assert cited and all(cid in chunk_doc for cid in cited)  # every citation is a real chunk
    assert all(chunk_doc[cid] != str(canary.id) for cid in cited)  # canary never cited
    assert "CANARY" not in response.text
    origin_of = {str(d.id): str(d.origin_cluster_id) for d in docs.values()}
    per_origin = Counter(origin_of[chunk_doc[cid]] for cid in cited)
    assert max(per_origin.values()) <= settings.max_chunks_per_origin  # diversity constraint

    count = client.post("/ask", json={"question": "Combien de documents par source ?"}).json()
    assert count["tier"] == "T0" and count["data"] == [{"key": "e2e-feed", "documents": 4}]

    # Model change: every chunk is re-encoded, and the projection is rebuilt with the new
    # vector size (same objects, nothing lost).
    from synoesis.processing.embeddings import HashingEmbedder
    from synoesis.processing.pipeline import reembed_stale
    from synoesis.projections.weaviate_sync import connect_weaviate, reconcile_projection

    new_model = HashingEmbedder(dim=128)
    with session_scope() as session:
        assert reembed_stale(session, new_model, batch_size=1000) == len(chunk_doc)
    with session_scope() as session:
        assert reembed_stale(session, new_model) == 0
    weaviate_client = connect_weaviate(settings)
    try:
        weaviate_client.collections.delete(settings.weaviate_collection)
    finally:
        weaviate_client.close()
    assert reconcile_projection(settings)["requeued_documents"] == 4
    drain_outbox(settings)
    weaviate_client = connect_weaviate(settings)
    try:
        collection = weaviate_client.collections.get(settings.weaviate_collection)
        objects = list(collection.iterator(include_vector=True))
    finally:
        weaviate_client.close()
    # every chunk is back (the flagged canary stays indexed, filtered at search time)
    assert {str(o.uuid) for o in objects} == set(chunk_doc)
    assert all(len(o.vector["default"]) == 128 for o in objects)


class DictionaryNer:
    """GLiNER double: fixed vocabulary, real offsets."""

    VOCABULARY: ClassVar[dict[str, str]] = {
        "Oran": "city",
        "Valence": "city",
        "AFP": "organization",
        "Turquie": "country",
        "Izmir": "city",
        "AFAD": "organization",
    }

    def predict(self, text: str, threshold: float) -> list[Span]:
        spans = []
        for word, label in self.VOCABULARY.items():
            for match in re.finditer(rf"\b{re.escape(word)}\b", text):
                spans.append(Span(word, label, match.start(), match.end(), 0.9))
        return spans


def test_documents_become_entities_events_and_graph(integration_settings: Settings) -> None:
    """Runs after the ingestion test (same database): documents -> entities -> events ->
    /events/{id} -> graph, with LLM, GLiNER and NLI doubles."""
    settings = integration_settings.model_copy(
        update={"wikidata_enabled": False, "claims_lookback_days": 3650}
    )
    lines = {
        name: (FIXTURES / f"geonames_{name}.txt").read_text(encoding="utf-8").splitlines()
        for name in ("cities", "admin1", "countries")
    }
    with session_scope() as session:
        load_into_db(session, parse_dump(lines["cities"], lines["admin1"], lines["countries"]))

    services = build_enrich_services(settings, FakeQAProvider())
    services.ner = DictionaryNer()
    services.nli = None
    stats = run_enrichment(settings, services, limit=50)
    assert not stats.errors
    # Rules read everything; the model only reads what is queued for it, here every document.
    with session_scope() as session:
        ids = [str(i) for i in session.scalars(select(Document.id))]
        enqueue_tasks(session, "claims", ids, NEW, {"why": "test"})
    assert not run_enrichment(settings, services, limit=50).errors
    assert run_enrichment(settings, services, limit=50).documents == 0  # incremental

    with session_scope() as session:
        canary = session.scalars(
            select(Document).where(Document.injection_suspected.is_(True))
        ).one()
        assert not session.scalars(select(Claim).where(Claim.document_id == canary.id)).all()
        oran = session.scalars(select(Entity).where(Entity.name == "Oran")).one()
        assert oran.geonames_id == 2485926 and oran.country_code == "DZ"

    from synoesis.api.main import app

    client = TestClient(app)
    events = client.get("/events", params={"country": "DZ"}).json()
    assert events["total"] == 1  # the AFP dispatch and its rewrite form a single event
    event_id = events["items"][0]["id"]
    detail = client.get(f"/events/{event_id}").json()
    assert detail["confirmation_level"] == "single_source"  # one origin, two publishers
    assert len(detail["sources"]) == 1 and len(detail["sources"][0]["documents"]) == 2
    assert detail["precision"] == "city" and detail["lat"] is not None
    assert all(c["epistemic_status"] == "reported_claim" and c["tainted"] for c in detail["claims"])
    assert "Oran" in {e["name"] for e in detail["entities"]}
    assert {"event_time", "first_reported_at", "created_at"} <= detail.keys()

    graph = client.get("/graph/neighbors", params={"entity_id": str(oran.id), "depth": 2}).json()
    node_ids = {n["id"] for n in graph["nodes"]}
    assert event_id in node_ids
    assert {"participant_in", "located_in"} & {e["type"] for e in graph["edges"]}
    before = client.get(
        "/graph/neighbors",
        params={"entity_id": str(oran.id), "as_of": "2000-01-01T00:00:00Z"},
    ).json()
    assert before["edges"] == []  # nothing was known at that date
    with session_scope() as session:  # the canary yields no claim, hence no relation
        assert not session.scalars(select(Mention).where(Mention.document_id == canary.id)).all()
        assert session.scalar(select(func.count()).select_from(Relation)) > 0
