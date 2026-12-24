"""R4 vital tests: linking, geocoding, claim extraction, event attachment, independence,
contradictions. Doubles only (no GLiNER, no NLI model, no LLM, no database)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from helpers import FIXTURES

from synoesis.core.models import LLMCache
from synoesis.enrich.claims import ChunkInput, ClaimExtractor
from synoesis.enrich.events import ClaimFeatures, EventFeatures, best_event, confirmation_level
from synoesis.enrich.gazetteer import MemoryGazetteer, parse_dump
from synoesis.enrich.geocode import Geocoder
from synoesis.enrich.linking import EntityLinker, WikidataClient
from synoesis.enrich.nli import ClaimText, find_contradictions
from synoesis.llm.budgets import Budget
from synoesis.llm.fake import ScriptedProvider
from synoesis.processing.embeddings import HashingEmbedder

WINDOW, MAX_KM, THRESHOLD = timedelta(hours=48), 300.0, 0.45


def wikidata(fixture: str) -> WikidataClient:
    body = (FIXTURES / fixture).read_bytes()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body))
    return WikidataClient("SynoesisBot/test", 1.0, transport, sleep=lambda _: None)


def test_ambiguous_entity_is_linked_to_the_right_qid() -> None:
    linker = EntityLinker(wikidata("wikidata_constantine.json"), HashingEmbedder(), 0.55)
    context = "Des manifestations ont eu lieu à Constantine, ville du nord-est de l'Algérie."
    result = linker.link("Constantine", context, "fr")
    assert result.qid == "Q900001"  # the Algerian city, not the Roman emperor


def test_entity_below_threshold_stays_local() -> None:
    linker = EntityLinker(wikidata("wikidata_unrelated.json"), HashingEmbedder(), 0.55)
    result = linker.link("Zorbalix", "Le ministre algérien a reçu Zorbalix à Alger.", "fr")
    assert result.qid is None and result.confidence < 0.55


@pytest.fixture(scope="module")
def geocoder() -> Geocoder:
    data = parse_dump(
        (FIXTURES / "geonames_cities.txt").read_text(encoding="utf-8").splitlines(),
        (FIXTURES / "geonames_admin1.txt").read_text(encoding="utf-8").splitlines(),
        (FIXTURES / "geonames_countries.txt").read_text(encoding="utf-8").splitlines(),
    )
    return Geocoder(MemoryGazetteer(data))


def test_constantine_resolves_to_algeria_with_country_context(geocoder: Geocoder) -> None:
    point = geocoder.resolve("Constantine", ["DZ"], "city")
    assert point is not None and (point.country_code, point.precision) == ("DZ", "city")
    assert point.geonameid == 2501152
    # Alternate names resolve too (Arabic name of Oran).
    oran = geocoder.resolve("وهران", ["DZ"], "city")
    assert oran is not None and oran.geonameid == 2485926


def test_country_only_mention_has_country_precision(geocoder: Geocoder) -> None:
    point = geocoder.resolve("Algérie", [], "country")
    assert point is not None and (point.country_code, point.precision) == ("DZ", "country")


class FakeSession:
    """Just enough of a Session for the LLM cache."""

    def __init__(self) -> None:
        self.rows: dict[str, LLMCache] = {}

    def get(self, model: type, key: str) -> LLMCache | None:
        return self.rows.get(key)

    def add(self, row: LLMCache) -> None:
        self.rows[row.key] = row


CHUNK_ID = str(uuid.UUID(int=1))
CHUNKS = [
    ChunkInput(
        CHUNK_ID,
        "Le port d'Oran a enregistré un trafic record en novembre. Les autorités saluent "
        "la hausse des exportations.",
    )
]


def claim(quote: str, chunk_id: str = CHUNK_ID, **extra: Any) -> dict[str, Any]:
    return {
        "subject": "Le port d'Oran",
        "predicate": "a enregistré",
        "object": "un trafic record",
        "place": "Oran",
        "time_from": "2026-11-30",
        "time_to": None,
        "quote": quote,
        "chunk_id": chunk_id,
        "category": "economy",
        **extra,
    }


def budget() -> Budget:
    return Budget(max_tokens=10_000, max_calls=3, max_seconds=30)


def test_invalid_extraction_output_is_rejected() -> None:
    provider = ScriptedProvider(lambda s, u: {"claims": [claim("x", category="war")]})
    session = FakeSession()
    result = ClaimExtractor(provider, "scripted").extract(session, "t", CHUNKS, budget())  # type: ignore[arg-type]
    assert result.rejected and result.claims == [] and session.rows == {}


def test_claim_citing_outside_its_chunk_is_dropped() -> None:
    def script(system: str, user: str) -> dict[str, Any]:
        return {
            "claims": [
                claim("Le port d'Oran a enregistré un trafic record en novembre."),
                claim("Le port a été fermé par l'armée.", chunk_id=CHUNK_ID),  # not in the text
                claim("un trafic record en novembre", chunk_id=str(uuid.UUID(int=99))),
            ]
        }

    result = ClaimExtractor(ScriptedProvider(script), "scripted").extract(
        FakeSession(),
        "t",
        CHUNKS,
        budget(),  # type: ignore[arg-type]
    )
    assert [c.claim.quote for c in result.claims] == [
        "Le port d'Oran a enregistré un trafic record en novembre."
    ]
    assert {reason for _, reason in result.dropped} == {
        "quote not found in chunk",
        "chunk not provided",
    }
    assert result.claims[0].time_from == datetime(2026, 11, 30, tzinfo=UTC)


def test_extraction_cache_prevents_any_second_llm_call() -> None:
    provider = ScriptedProvider(
        lambda s, u: {"claims": [claim("Les autorités saluent la hausse des exportations.")]}
    )
    extractor, session = ClaimExtractor(provider, "scripted"), FakeSession()
    first = extractor.extract(session, "t", CHUNKS, budget())  # type: ignore[arg-type]
    second = extractor.extract(session, "t", CHUNKS, budget())  # type: ignore[arg-type]
    assert len(provider.calls) == 1 and second.cached and not first.cached
    assert [c.claim.quote for c in second.claims] == [c.claim.quote for c in first.claims]
    # Spotlighting: the chunk travels inside nonce-marked data tags.
    system, user = provider.calls[0]
    nonce = user.split("<data-", 1)[1].split(">", 1)[0]
    assert f"</data-{nonce}>" in user and f"<data-{nonce}>" in system


T0 = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
ORAN = (35.6969, -0.6331)
QID_ENTITIES = frozenset({uuid.UUID(int=10), uuid.UUID(int=11)})  # same QIDs in any language


def event(category: str, entities: frozenset[uuid.UUID], embedding: list[float]) -> EventFeatures:
    return EventFeatures(uuid.uuid4(), category, T0, *ORAN, "DZ", entities, embedding)


def test_same_fact_in_two_languages_joins_one_event() -> None:
    embed = HashingEmbedder()
    fr, en = embed.embed(
        [
            "Le port d'Oran bloqué par une grève des dockers",
            "Oran port blocked by a dockworkers strike",
        ]
    )
    existing = event("protest", QID_ENTITIES, fr)
    english = ClaimFeatures("protest", T0 + timedelta(hours=6), *ORAN, "DZ", QID_ENTITIES, en)
    assert best_event(english, [existing], WINDOW, MAX_KM, THRESHOLD) == existing


def test_two_distinct_facts_in_the_same_place_make_two_events() -> None:
    embed = HashingEmbedder()
    strike, quake = embed.embed(["Grève des dockers au port d'Oran", "Séisme de magnitude 4,9"])
    existing = event("protest", QID_ENTITIES, strike)
    other_fact = ClaimFeatures(
        "natural_disaster", T0, *ORAN, "DZ", frozenset({uuid.UUID(int=20)}), quake
    )
    same_category = ClaimFeatures("protest", T0, *ORAN, "DZ", frozenset({uuid.UUID(int=21)}), quake)
    assert best_event(other_fact, [existing], WINDOW, MAX_KM, THRESHOLD) is None
    assert best_event(same_category, [existing], WINDOW, MAX_KM, THRESHOLD) is None


def test_independence_counts_origins_not_articles() -> None:
    # Three outlets reprinting one AFP dispatch: one origin, three publishers.
    assert confirmation_level(origins=1, publishers=3) == "single_source"
    assert confirmation_level(origins=2, publishers=2) == "corroborated"
    assert confirmation_level(origins=3, publishers=3) == "widely_reported"


class FakeNli:
    def __init__(self, scores: dict[tuple[str, str], float]) -> None:
        self.scores = scores

    def contradiction(self, premise: str, hypothesis: str) -> float:
        return self.scores.get((premise, hypothesis), 0.05)


def test_contradiction_above_threshold_is_flagged() -> None:
    nli = FakeNli({("12 morts", "aucune victime"): 0.93})
    new = ClaimText("b", "doc-2", "aucune victime")
    others = [
        ClaimText("a", "doc-1", "12 morts"),
        ClaimText("c", "doc-3", "bilan de 12 morts"),
        ClaimText("d", "doc-2", "12 morts"),  # same document: never compared
    ]
    assert find_contradictions(nli, new, others, 0.8) == [("a", "b", 0.93)]


def test_one_publisher_never_corroborates_itself() -> None:
    assert confirmation_level(origins=2, publishers=1) == "single_source"
