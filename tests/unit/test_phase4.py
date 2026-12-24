from types import SimpleNamespace

from synoesis.agents.answer_cache import compatible
from synoesis.agents.structured import parse_answer
from synoesis.alerts.engine import matches_watchlist
from synoesis.alerts.severity import severity_of
from synoesis.analysis.communities import community_kind
from synoesis.analysis.synonyms import mentions
from synoesis.llm.fake import guess_category

OBSERVED = """{
  "answer": "Putin a réaffirmé ses objectifs.",
  "claims": [{
    "id": "4b44445e-9f02-460a-8790-190033f880a8",
    "text": "Putin doubles down",
    "epistemic_status": "reported_claim",
    "event": "Ukraine",
    "confirmation": "corroborated",
    "date": "2026-12-01"
  }],
  "missing_information": [],
  "sources": ["4b44445e-9f02-460a-8790-190033f880a8"]
}"""


def test_observed_stream_shape_is_repaired_then_validated():
    answer, trace = parse_answer(OBSERVED)
    assert answer is not None
    assert answer.claims[0].chunk_ids == ["4b44445e-9f02-460a-8790-190033f880a8"]
    assert answer.missing_information is None
    assert trace["retry"] == "repaired"


def test_repair_does_not_invent_a_missing_answer():
    answer, trace = parse_answer('{"claims": [], "missing_information": null, "sources": []}')
    assert answer is None
    assert trace["retry"] == "repair_failed"


def test_opposite_intents_are_not_compatible():
    assert not compatible("Comment supprimer mon compte ?", "Comment restaurer mon compte ?")
    assert compatible("Situation au Mali", "Que se passe-t-il au Mali")


def test_seisme_matches_earthquake_and_mali_does_not_match_malinin():
    assert mentions("séisme", "Earthquake M5.0 - Molucca Sea")
    assert mentions("séisme", "地震が起きた")
    assert not mentions("Mali", "Malinin wins the final")
    assert mentions("Mali", "offensive au Mali")


def test_sahel_zone_keeps_other_category():
    watch = SimpleNamespace(
        countries=["ML", "NE"],
        bbox=None,
        zones=[],
        categories=["political_violence", "protest"],
        keywords=[],
        entity_ids=[],
        rules=[],
        thresholds={},
    )
    assert matches_watchlist(watch, country="ML", category="other", title="Bamako")


def test_severity_ignores_alarmist_wording():
    calm = severity_of(category="sport", confirmation="single_source", origins=1, contradictions=0)
    confirmed = severity_of(
        category="political_violence", confirmation="widely_reported", origins=3, contradictions=0
    )
    assert calm == "info"
    assert confirmed == "critical"
    popular = severity_of(
        category="sport", confirmation="widely_reported", origins=4, contradictions=0
    )
    assert popular == "moderate"


def test_community_kind_does_not_call_cooccurrence_a_faction():
    assert community_kind([], ["co_mentioned", "co_mentioned"]) == "cooccurrence"
    assert community_kind(["ally", "ally"], ["stance"]) == "documented_alliance"


def test_lexical_rules_cover_previous_gold_misses():
    assert guess_category("Boxe : Anthony Joshua bat Tyson Fury") == "sport"
    assert (
        guess_category("L’Institut national de sismologie a enregistré une secousse")
        == "natural_disaster"
    )
    assert guess_category("Moscou intensifie son offensive") == "political_violence"
