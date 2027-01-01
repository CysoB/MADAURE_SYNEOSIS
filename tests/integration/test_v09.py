"""The separate stages on a real database, the settings applied without a restart, and the fixes
of the review that touch the data."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from synoesis.core.config import Settings
from synoesis.core.db import rehearsal, session_scope
from synoesis.core.models import (
    CONFIRMATION_CHANGED,
    Alert,
    Document,
    Entity,
    EntityMerge,
    EpistemicStatus,
    Event,
    EventUpdate,
    FlowSetting,
    Source,
    Watchlist,
)
from synoesis.core.storage import MinioObjectStore
from synoesis.flow import manage
from synoesis.flow import settings as flow
from synoesis.flow.embed import EmbedStage, pending_embed
from synoesis.flow.settings import FlowSettings
from synoesis.flow.sources import METADATA
from synoesis.ingest.core.health import upsert_source
from synoesis.ingest.core.models import RawItem, SourceConfig, SourceStatus
from synoesis.ingest.core.runner import build_services, run_source
from synoesis.processing.dedup import DedupIndex
from synoesis.processing.embeddings import HashingEmbedder
from synoesis.processing.injection import RegexDetector
from synoesis.processing.pipeline import Processor
from synoesis.processing.revision import retract
from tests.helpers import FakeWeb, source

pytestmark = pytest.mark.integration


def _source(name: str) -> None:
    with session_scope() as session:
        if session.get(Source, name) is None:
            session.add(
                Source(id=name, name=name, kind="rss", status="active", schedule="1h", config={})
            )


def _item(name: str, url: str, title: str, text: str, language: str = "fr") -> RawItem:
    return RawItem(
        source_id=name, channel="rss", url=url, title=title, text=text, language=language,
        published_at=datetime.now(UTC), raw_ref="bronze/v09", sha256="0" * 64,
        content_policy="allowed",
    )  # fmt: skip


def _one(url: str) -> Any:
    return select(Document).where(Document.url == url)


def test_settings_are_applied_kept_and_signed(integration_settings: Settings) -> None:
    flow.forget()
    with session_scope() as session:
        first = flow.load(session)
        assert not first.collect and not first.analyse  # nothing starts by itself
        changes = flow.save(session, first.model_copy(update={"intensity": 30}), "analyst")
    assert changes == {"intensity": [80, 30]}
    assert flow.current().intensity == 30  # no restart
    with session_scope() as session:
        row = session.scalars(select(FlowSetting).order_by(FlowSetting.id.desc())).first()
        assert row is not None and row.actor == "analyst" and row.changes == changes
        assert flow.save(session, flow.load(session), "analyst") == {}  # nothing new, no row


def test_an_article_goes_through_the_stages_and_metadata_waits(
    integration_settings: Settings,
) -> None:
    feed = "https://v09.example.org/rss"
    cfg = SourceConfig(
        id="v09-feed", kind="rss", language="fr", url=feed, license="test",
        status=SourceStatus.active,
    )  # fmt: skip
    with session_scope() as session:
        upsert_source(session, cfg)
        manage.change(session, [cfg.id], {"mode": METADATA, "priority": "haute"}, None, "analyst")
    web = FakeWeb()
    entries = "".join(
        f"<item><title>Le maire de Ségou annonce {t}</title><link>https://v09.example.org/{i}</link>"
        f"<description>Texte {t} du maire.</description></item>"
        for i, t in enumerate(("un pont", "une école", "un hôpital"))
    )
    body = f'<rss version="2.0"><channel><title>x</title>{entries}</channel></rss>'
    web.add(feed, body)
    services = build_services(integration_settings, MinioObjectStore(integration_settings), defer=True)  # fmt: skip  # noqa: E501
    services.transport = httpx.MockTransport(web.handler)
    assert run_source(cfg, services).new == 3
    with session_scope() as session:
        rows = session.scalars(select(Document).where(Document.source_id == cfg.id)).all()
        assert {(d.hold, d.priority) for d in rows} == {(METADATA, 2)}
        assert all(c.embedding is None for d in rows for c in d.chunks)
        assert not [d for d in pending_embed(session, 50) if d.source_id == cfg.id]
        assert manage.release(session, cfg.id) == 3
    with session_scope() as session:
        ids = [d.id for d in pending_embed(session, 50) if d.source_id == cfg.id]
    assert len(ids) == 3
    stage = EmbedStage(integration_settings, HashingEmbedder(), RegexDetector())
    assert stage.run(ids)["documents"] == 3
    with session_scope() as session:
        assert not [d for d in pending_embed(session, 50) if d.source_id == cfg.id]


def test_a_removed_source_keeps_its_articles_and_comes_back(integration_settings: Settings) -> None:
    _source("v09-gone")
    with session_scope() as session:
        before = session.scalar(select(func.count()).select_from(Document))
        manage.change(session, ["v09-gone"], {}, "retired", "analyst")
    with session_scope() as session:
        row = session.get(Source, "v09-gone")
        assert row is not None and row.status == "retired"
        assert session.scalar(select(func.count()).select_from(Document)) == before
        manage.change(session, ["v09-gone"], {}, "resume", "analyst")
        assert row.status == "active"
        with pytest.raises(KeyError):
            manage.change(session, ["v09-gone", "absente"], {"priority": "basse"}, None, "analyst")


def test_proposals_wait_for_a_click(integration_settings: Settings) -> None:
    with session_scope() as session:
        assert manage.ensure_proposals(session) == 15
        session.flush()
        assert manage.ensure_proposals(session) == 0
        assert session.get(Source, "reliefweb-officiel") is None
        manage.decide(session, integration_settings, "causeur", False)
        assert session.get(Source, "causeur") is None


def test_a_rehearsal_leaves_nothing(integration_settings: Settings) -> None:
    with rehearsal():
        _source("v09-rehearsed")
        with session_scope(readonly=True) as session:
            assert session.get(Source, "v09-rehearsed") is not None
    with session_scope() as session:
        assert session.get(Source, "v09-rehearsed") is None


def test_an_article_that_comes_back_unchanged_is_no_longer_retracted(
    integration_settings: Settings,
) -> None:
    """Review 8, 9 and 10."""
    for name in ("v09-a", "v09-b"):
        _source(name)
    processor = Processor(HashingEmbedder(), RegexDetector(), DedupIndex())
    url = "https://a.example.org/v09"
    text = "Le gouvernement du Mali annonce la réouverture de la route de Gao après des combats."
    first = _item("v09-a", url, "La route de Gao rouvre au Mali", text)
    with session_scope() as session:
        processor.process(session, [first], source(id="v09-a", fulltext="allowed"))
        document = session.scalars(_one(url)).one()
        assert "ML" in document.countries
        retract(session, document, "page absente")
    copy = "https://b.example.org/v09"
    with session_scope() as session:  # 9: its copy elsewhere can be found
        processor.process(
            session,
            [_item("v09-b", copy, first.title, text)],
            source(id="v09-b", fulltext="allowed"),
        )
        assert session.scalars(_one(copy)).one().duplicate_of is None
    with session_scope() as session:  # 8: the same page answers again
        processor.process(session, [first], source(id="v09-a", fulltext="allowed"))
        assert session.scalars(_one(url)).one().retracted_at is None
    with session_scope() as session:  # 10: corrected from Mali to Niger
        new = "The government of Niger announces that the road to Agadez is open after fights."
        item = _item("v09-a", url, "The road to Agadez opens again in Niger", new, "en")
        processor.process(session, [item], source(id="v09-a", fulltext="allowed"))
        document = session.scalars(_one(url)).one()
        assert "NE" in document.countries and "ML" not in document.countries
        assert document.language == "en"


def _entity(session: Any, name: str, qid: str | None, mentions: int) -> Entity:
    row = Entity(
        id=uuid.uuid4(), norm_key=f"person:{uuid.uuid4().hex}", name=name, entity_type="person",
        wikidata_qid=qid, mention_count=mentions, aliases=[], first_seen=datetime.now(UTC),
        last_seen=datetime.now(UTC), meta={},
    )  # fmt: skip
    session.add(row)
    session.flush()
    return row


def test_two_wikidata_entities_are_never_merged_and_old_merges_come_apart(
    integration_settings: Settings,
) -> None:
    """Review 5."""
    from synoesis.enrich.entity_merge import merge, merge_duplicates, separate_conflicts

    with session_scope() as session:
        a = _entity(session, "Zorba Quelqu'un", "Q900001", 5)
        b = _entity(session, "Zorba Quelqu'un", "Q900002", 3)
        c = _entity(session, "Zorba Quelqu'un", None, 2)
        assert merge_duplicates(session)["doubtful"] >= 1
        assert not any((e.meta or {}).get("merged_into") for e in (a, b, c))
        merge(session, a, b, "auto", "même identité")
        later = merge(session, a, c, "auto", "même identité")
        assert a.mention_count == 10
        assert separate_conflicts(session) == {"separated": 1, "made_again": 1}
        assert (a.mention_count, b.mention_count, c.mention_count) == (7, 3, 0)
        rows = session.scalars(select(EntityMerge).where(EntityMerge.kept_id == a.id)).all()
        assert len(rows) == 3 and later.undone_at is not None  # everything stays in the history
        assert sum("identifiants Wikidata" in r.reason for r in rows) == 1
        session.rollback()


def test_a_change_of_confirmation_raises_a_bounded_number_of_alerts(
    integration_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 4 and 23."""
    from synoesis.alerts import runner

    order: list[int] = []
    with session_scope() as session:
        session.add(Watchlist(name="v09", countries=["XK"], enabled=True))
        for i in range(30):
            event = Event(
                id=uuid.uuid4(), title=f"Fait {i}", category="conflict", country_code="XK",
                confirmation_level="corroborated", independent_origins=2,
                epistemic_status=EpistemicStatus.reported_claim,
                created_at=datetime(2020, 1, 1, tzinfo=UTC),
            )  # fmt: skip
            session.add(event)
            session.flush()
            session.add(EventUpdate(event_id=event.id, kind=CONFIRMATION_CHANGED, detail={}))

    def send(*_: Any, **__: Any) -> bool:
        with session_scope() as session:  # already written when the notification leaves
            order.append(session.scalar(select(func.count()).select_from(Alert)) or 0)
        return True

    monkeypatch.setattr(runner, "send", send)
    runner.run_cycle(integration_settings)
    with session_scope() as session:
        rule = select(func.count()).select_from(Alert).where(Alert.rule == "confirmation_change")
        assert session.scalar(rule) == runner.CONFIRMATIONS_MAX
    assert all(n > 0 for n in order)


def test_the_index_keeps_what_was_written_meanwhile(
    integration_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 11."""
    from synoesis.projections import weaviate_sync as sync

    answers = iter([{"a": "d1"}, {"a": "d1", "b": "d2"}])  # « b » arrives between the two lists
    monkeypatch.setattr(sync, "all_indexable_chunk_ids", lambda _: next(answers))
    deleted: list[list[str]] = []
    index: Any = type(
        "I", (),
        {"chunk_ids": lambda _: {"a", "b", "c"}, "delete_ids": lambda _, i: deleted.append(i)},
    )()  # fmt: skip
    with session_scope() as session:
        assert sync.reconcile(session, index)["deleted"] == 1
    assert deleted == [["c"]]


def test_an_index_message_is_tried_once_in_a_pass(integration_settings: Settings) -> None:
    """Review 12."""
    from synoesis.core.outbox import DOCUMENT_INDEXED, SqlOutboxStore, enqueue

    with session_scope() as session:
        enqueue(session, "document", str(uuid.uuid4()), DOCUMENT_INDEXED)
        session.flush()
        seen: set[int] = set()
        store = SqlOutboxStore(session, seen=seen)
        first = store.fetch_pending(1000)
        store.mark_failed(first[-1].id, "x")
        assert store.fetch_pending(1000) == []
        assert SqlOutboxStore(session).fetch_pending(1000)  # the next pass takes it again
        session.rollback()


def test_settings_travel_in_a_file_and_never_start_a_collection(
    integration_settings: Settings,
) -> None:
    from fastapi.testclient import TestClient

    from synoesis.api.main import create_app

    client = TestClient(create_app())
    flow.forget()
    assert client.patch("/flow", json={"intensity": 55}).json()["changes"]
    file = client.get("/flow/export").json()
    assert file["settings"]["intensity"] == 55 and "key" not in str(file).lower()
    file["settings"] |= {"collect": True, "analyse": True, "intensity": 100}
    read = client.post("/flow/import", json=file)
    assert read.status_code == 200
    assert (read.json()["collect"], read.json()["intensity"]) == (False, 100)
    assert client.get("/flow").json()["settings"]["intensity"] == 55  # looked at, not applied
    file["settings"]["unknown"] = 1
    assert client.post("/flow/import", json=file).status_code == 422
    assert client.post("/flow/import", json={**file, "format": "other"}).status_code == 422


def test_default_values_are_restored_for_the_next_tests() -> None:
    flow.forget()
    with session_scope() as session:
        flow.save(session, FlowSettings(), "test")
