"""An actor has one entity; a merge undoes cleanly; a queued investigation waits."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import (
    Chunk,
    Document,
    Entity,
    EntityMerge,
    EpistemicStatus,
    Investigation,
    Mention,
    Relation,
    Source,
)
from synoesis.enrich.entity_merge import merge, merge_duplicates, split, undo

pytestmark = pytest.mark.integration
NOW = datetime(2026, 12, 25, tzinfo=UTC)


def _entity(session, name: str, kind: str, mentions: list[str], document, chunk) -> Entity:
    entity = Entity(
        id=uuid.uuid4(), norm_key=f"{kind}:{name}:{uuid.uuid4()}", name=name, entity_type=kind,
        aliases=[], mention_count=len(mentions), first_seen=NOW, last_seen=NOW, meta={},
    )  # fmt: skip
    session.add(entity)
    session.flush()
    for text in mentions:
        session.add(
            Mention(document_id=document.id, chunk_id=chunk.id, entity_id=entity.id, text=text,
                    label=kind, start=0, end=len(text), score=0.9)
        )  # fmt: skip
    return entity


@pytest.fixture
def document_id(integration_settings: Settings) -> uuid.UUID:
    with session_scope() as session:
        if session.get(Source, "v06-src") is None:
            session.add(
                Source(
                    id="v06-src", name="v06", kind="rss", status="active", schedule="1h", config={}
                )
            )
            session.flush()
        url = f"https://example.org/{uuid.uuid4()}"
        doc = Document(
            id=uuid.uuid4(),
            source_id="v06-src",
            url=url,
            canonical_url=url,
            title="t",
            channel="rss",
            raw_ref="bronze/x",
            raw_sha256="0" * 64,
            content_hash=uuid.uuid4().hex,
            collected_at=NOW,
            updated_at=NOW,
            content_policy="excerpt",
            origin_cluster_id=uuid.uuid4(),
        )
        session.add(doc)
        session.flush()
        session.add(Chunk(id=uuid.uuid4(), document_id=doc.id, ordinal=0, text="t", char_count=1))
        return doc.id


def test_merge_moves_everything_and_undo_puts_it_back(document_id: uuid.UUID) -> None:
    with session_scope() as session:
        doc = session.get(Document, document_id)
        chunk = session.scalars(select(Chunk).where(Chunk.document_id == document_id)).one()
        a = _entity(session, "JNIM", "organization", ["JNIM"] * 3, doc, chunk)
        b = _entity(session, "GSIM", "armed_group", ["GSIM"], doc, chunk)
        c = _entity(session, "FAMa", "organization", ["FAMa"], doc, chunk)
        for src in (a, b):
            session.add(
                Relation(
                    edge_key=f"co_mentioned:{src.id}:{c.id}",
                    src_entity_id=src.id,
                    dst_entity_id=c.id,
                    relation_type="co_mentioned",
                    recorded_from=NOW,
                    weight=1,
                    claim_ids=[],
                    epistemic_status=EpistemicStatus.reported_claim,
                )
            )
        session.flush()

        def state():
            session.expire_all()
            edges = select(Relation.edge_key, Relation.src_entity_id, Relation.recorded_to)
            names = select(Mention.text, Mention.entity_id).where(Mention.document_id == doc.id)
            return (
                sorted(map(str, session.execute(edges.where(Relation.dst_entity_id == c.id)))),
                sorted(map(str, session.execute(names))),
                (a.name, a.aliases, a.mention_count, b.mention_count, b.meta),
            )

        before = state()
        row = merge(session, a, b, "analyst", "même groupe")
        assert a.mention_count == 4 and b.mention_count == 0 and "GSIM" in a.aliases
        assert before != state()
        undo(session, row)
        assert state() == before
        with pytest.raises(ValueError):
            undo(session, row)

        # The machine merges the known names, but never one that a person undid.
        merge_duplicates(session)
        pairs = session.execute(
            select(EntityMerge.kept_id, EntityMerge.merged_id).where(
                EntityMerge.undone_at.is_(None), EntityMerge.merged_id == b.id
            )
        ).all()
        assert (a.id, b.id) not in [tuple(p) for p in pairs]
        session.rollback()


def test_split_separates_two_people_under_one_name(document_id: uuid.UUID) -> None:
    with session_scope() as session:
        doc = session.get(Document, document_id)
        chunk = session.scalars(select(Chunk).where(Chunk.document_id == document_id)).one()
        one = _entity(session, "Ali Ben", "person", ["Ali Ben", "Ali Ben", "Omar Ben"], doc, chunk)
        fresh = split(session, one, "Omar Ben")
        assert (one.mention_count, fresh.mention_count) == (2, 1)
        with pytest.raises(ValueError):
            split(session, one, "Ali Ben")  # nothing would be left
        session.rollback()


def test_a_queued_investigation_waits_for_its_time(
    integration_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from synoesis.agents.router import route
    from synoesis.agents.t2 import service

    launched: list[uuid.UUID] = []
    monkeypatch.setattr(service, "_launch", lambda i, *a, **k: launched.append(i))
    later = datetime.now(UTC) + timedelta(hours=2)
    monkeypatch.setattr(service, "investigation_wait", lambda *a, **k: later)
    question = "Compare la situation sécuritaire au Mali et au Niger"
    created = service.start(question, route(question))
    with session_scope() as session:
        row = session.get(Investigation, created)
        assert row.status == "queued" and row.not_before == later and row.queue_reason
    assert service.launch_due() is None and not launched  # not its time yet

    monkeypatch.setattr(service, "investigation_wait", lambda *a, **k: None)
    with session_scope() as session:
        session.get(Investigation, created).not_before = NOW
    try:
        assert service.launch_due() == created and launched == [created]
    finally:
        service._active.discard(created)


def test_positions_are_thinned_then_dropped(integration_settings: Settings) -> None:
    from synoesis.core.models import Signal
    from synoesis.signals.store import add_signal, purge_raw

    now = datetime.now(UTC)
    ages = [50 * 60, 130, 129, 128, 5, 4]  # minutes: too old, three in one step, two recent
    with session_scope() as session:
        base = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=3)
        for n, age in enumerate(ages):
            ts = (
                now - timedelta(minutes=age)
                if age < 60 or age > 1000
                else base + timedelta(minutes=n)
            )
            add_signal(session, source="opensky", signal_type="position", zone="z", ts=ts, value=1,
                       raw=True, attributes={"icao24": "abc"}, lon=1.0, lat=1.0)  # fmt: skip
        session.flush()
        assert purge_raw(session, 48, 10, 1000) == 3
        assert purge_raw(session, 48, 10, 2) == 1  # the cap removes the oldest
        assert len(session.scalars(select(Signal).where(Signal.zone == "z")).all()) == 2
        session.rollback()
