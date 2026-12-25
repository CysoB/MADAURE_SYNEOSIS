"""Claims by rules, disagreements, segmentation, checks of the translation."""

from datetime import UTC, datetime, timedelta

import pytest

from synoesis.analysis.disputes import Statement, compare, tolls
from synoesis.enrich.claims import ChunkInput
from synoesis.enrich.extractive import METHOD, EntitySpan, attribution, extract, sentences
from synoesis.processing import mt
from synoesis.processing.segment import script_language, spaced

TEXT = (
    "Le ministère de la Défense a déclaré que l'attaque de Gao a fait 12 morts lundi. "
    "La recette du couscous est simple. Suivez-nous sur nos réseaux ?"
)


def _spans(text: str, *names: tuple[str, str]) -> list[EntitySpan]:
    return [EntitySpan("c1", n, k, text.index(n), text.index(n) + len(n)) for n, k in names]


def test_a_rule_claim_is_a_sentence_of_the_text_word_for_word():
    spans = _spans(TEXT, ("ministère de la Défense", "organization"), ("Gao", "city"))
    result = extract("Attaque", "fr", [ChunkInput("c1", TEXT)], spans)
    assert result.model == METHOD and len(result.claims) == 1
    claim = result.claims[0].claim
    assert claim.quote in TEXT and claim.category == "political_violence"
    assert "ministère de la Défense" in claim.subject and claim.place == "Gao"


def test_no_entity_or_no_trigger_gives_no_claim():
    assert not extract("x", "fr", [ChunkInput("c", "Une attaque a eu lieu hier soir.")], []).claims
    text = "Emmanuel Macron aime beaucoup la musique classique."
    assert not extract(
        "x", "fr", [ChunkInput("c1", text)], _spans(text, ("Emmanuel Macron", "person"))
    ).claims


@pytest.mark.parametrize(
    ("text", "speaker"),
    [
        ("Selon Reuters, le port est fermé.", "Reuters"),
        ("قال وزير الخارجية إن المفاوضات مستمرة.", "وزير الخارجية"),
        ("据新华社报道，双方举行会谈。", "新华社"),
        ("По словам Пескова, переговоры продолжаются.", "Пескова"),
    ],
)
def test_attribution_names_the_speaker(text: str, speaker: str):
    found = attribution(text)
    assert found and speaker in found[0]


def test_sentences_keep_their_offsets():
    for s in sentences(TEXT):
        assert TEXT[s.start : s.end] == s.text


def test_tolls_are_read_across_languages():
    assert tolls("12 personnes tuées et 30 blessées") == {"morts": {12}, "blessés": {30}}
    assert tolls("مقتل 7 جنود") == {"morts": {7}}
    assert tolls("爆発で16人死亡") == {"morts": {16}}


def test_a_later_higher_toll_is_an_update_not_a_dispute():
    now = datetime(2026, 12, 25, tzinfo=UTC)
    low, high = "L'attaque de Gao a fait 5 morts.", "L'attaque de Gao a fait 9 morts."
    assert compare(Statement(low, at=now), Statement(high, at=now), 0.9).kind == "number"
    assert compare(Statement(low, at=now), Statement(high, at=now + timedelta(days=1)), 0.9) is None
    assert compare(Statement("Au moins 5 morts à Gao."), Statement(high), 0.9) is None


def test_double_negation_is_not_a_dispute():
    a, b = Statement("Le port n'est pas fermé."), Statement("Le port est ouvert.")
    assert compare(a, b, 0.8) is None
    assert compare(Statement("Le port est fermé."), b, 0.8).kind == "opposite"


def test_scripts_and_words():
    assert script_language("台灣國防部說，解放軍軍機進入") == "zh-hant"
    assert script_language("中国国家主席习近平") == "zh"
    text = "パキスタンで爆発 16人死亡"
    cut, offsets = spaced(text)
    assert all(cut[i] in (" ", text[o]) for i, o in enumerate(offsets)) and len(cut) == len(offsets)


def test_translation_checks_numbers_and_loops():
    assert mt.check("12 000 soldats", "12,000 soldiers") == []
    assert mt.check("1.2万人", "12,000 people") == []
    assert "14" in mt.check("14 morts", "Several dead")
    assert mt.check("Bonjour", "the the the the the the the")


def test_translation_routes():
    assert mt.route("zh-hant", "fr") == [
        ("opus-mt-zh-en", "zh-hant", "en"),
        ("opus-mt-en-fr", "en", "fr"),
    ]
    assert mt.route("fr", "fr") is None and mt.route("tlh", "fr") is None
