"""Exports, coverage measures, source sheets and public posts."""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections import Counter
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import numpy as np
import pytest

from synoesis.agents.verification import Verifier
from synoesis.analysis.coverage import (
    Atom,
    align,
    binomial_at_most,
    check_headline,
    conflicts_between,
    distinctive,
    gauges,
    kind_of,
)
from synoesis.core.config import Settings
from synoesis.core.storage import MemoryObjectStore
from synoesis.export.build import grounded_answer, percent
from synoesis.export.document import Reference, Report, render
from synoesis.ingest.connectors.base import build_context
from synoesis.ingest.connectors.social import BlueskyConnector, TelegramConnector
from synoesis.ingest.core.models import SourceConfig
from synoesis.ingest.core.ownership import FACTS, fact_for, group_for, write_field
from synoesis.ingest.core.sheet import blocked_reason, complete, missing

# --- exports --------------------------------------------------------------------------------


def sample() -> Report:
    report = Report("Essai : l'Algérie\x00 et الجزائر", "Investigation", datetime.now(UTC))
    number = report.cite(Reference("Titre 日本", "Source", "https://example.org/a", None, "C"))
    assert report.cite(Reference("autre", "Source", "https://example.org/a", None, "C")) == number
    report.add("heading", "Réponse")
    report.add("claim", "أعلنت الجزائر عن اتفاق", refs=[number], note="vérifiée · cotation C2")
    report.add("table", headers=["A", "B"], rows=[["1", "absente"]], widths=[1, 1])
    report.method.append("Méthode")
    return report


def test_docx_and_pdf_carry_citations_grades_sources_and_method() -> None:
    docx = render(sample(), "docx")
    with zipfile.ZipFile(io.BytesIO(docx)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    text = re.sub(r"<[^>]+>", " ", xml)
    for expected in ("[1]", "cotation C2", "https://example.org/a", "Méthode", "date inconnue"):
        assert expected in text
    assert "w:bidi" in xml  # Arabic paragraphs are written right to left
    pdf = render(sample(), "pdf")
    assert pdf.startswith(b"%PDF") and b"/URI (https://example.org/a)" in pdf


def test_an_old_answer_is_controlled_before_export() -> None:
    old = {"answer": "Une phrase sans preuve.", "claims": []}
    found = grounded_answer(old, lambda: Verifier(None))
    assert found.sentences == [] and len(found.removed) == 1
    assert percent(None) == "non établie"
    assert percent(0.999).startswith("plus de 99")


# --- coverage -------------------------------------------------------------------------------


class Nli:
    """Equal texts entail each other; a text and its « pas » form contradict."""

    def scores(self, premise: str, hypothesis: str) -> dict[str, float]:
        if premise.replace(" pas", "") == hypothesis.replace(" pas", ""):
            key = "entailment" if premise == hypothesis else "contradiction"
            return {key: 0.95}
        return {"neutral": 0.9}


def atom(text: str, document: str, group: str, vector: tuple[float, float]) -> Atom:
    v = np.asarray(vector, dtype=np.float32)
    return Atom(text, document, f"s-{document}", group, v / np.linalg.norm(v))


def test_a_blind_spot_needs_volume_and_a_significant_gap() -> None:
    assert binomial_at_most(0, 10, 0.5) == pytest.approx(0.5**10)
    usual = Counter({"private": 500, "state_controlled": 400, "unknown": 100})
    few = gauges(Counter({"private": 4}), {}, usual, str)
    assert not any(g.blind for g in few) and all(g.p_value is None for g in few)
    many = {g.key: g for g in gauges(Counter({"private": 20}), {}, usual, str)}
    assert many["state_controlled"].blind and many["state_controlled"].documents == 0
    assert not many["private"].blind
    assert many["unknown"].p_value is None  # an unfilled sheet is not a group


def test_opposite_statements_are_conflicts_not_the_same_fact() -> None:
    atoms = [
        atom("le port est fermé", "a", "private", (1, 0)),
        atom("le port est fermé", "b", "state_controlled", (1, 0)),
        atom("le port est pas fermé", "c", "private", (1, 0.05)),
        atom("il pleut", "a", "private", (0, 1)),
    ]
    clusters = align(atoms, Nli())
    assert [len(c.atoms) for c in clusters] == [2, 1, 1]
    assert [kind_of(c, 2, 3) for c in clusters] == ["common", "group_only", "group_only"]
    assert [(i, j) for i, j, *_ in conflicts_between(clusters, Nli())] == [(0, 1)]


def test_vocabulary_is_relative_to_a_prior() -> None:
    background = Counter({"port": 500, "commun": 500, "rare": 2})
    counts = {
        "a": Counter({"rare": 12, "commun": 30}),
        "b": Counter({"port": 10, "commun": 30}),
    }
    found = distinctive(counts, background)
    assert found["a"][0][0] == "rare"
    assert all(word != "commun" for terms in found.values() for word, *_ in terms)
    assert distinctive({"a": Counter({"x": 5})}, background) == {}


def test_headline_is_unmeasured_without_a_body() -> None:
    assert check_headline("Titre", ["Titre"], Nli())[0] == "unmeasured"
    body = "le port est pas fermé"
    assert check_headline("le port est fermé", [body, "x" * 200], Nli())[0] == "contradicted"
    assert check_headline("autre chose", ["y" * 200], Nli())[0] == "exaggerated"


# --- source sheets --------------------------------------------------------------------------


def test_ownership_only_comes_from_a_cited_fact() -> None:
    assert all(f.evidence.startswith(("https://", "http://")) for f in FACTS)
    assert not any(f.group == "partisan" for f in FACTS)
    assert fact_for("echorouk-ar") is None  # nothing cited: stays empty
    assert group_for(None, "DZ", "DZ") == "unknown"
    assert group_for("state_controlled", "QA", "ML") == "foreign_state_media"
    assert group_for("state_controlled", "ML", "ML") == "state_controlled"


def test_a_sheet_edit_needs_an_evidence_and_keeps_the_previous_value() -> None:
    added: list[Any] = []
    session: Any = SimpleNamespace(add=added.append)
    source: Any = SimpleNamespace(id="s", ownership=None, country="DZ", profile={})
    with pytest.raises(ValueError):
        write_field(session, source, "ownership", "private", " ", "analyst")
    with pytest.raises(ValueError):
        write_field(session, source, "ownership", "left-wing", "https://x", "analyst")
    assert write_field(session, source, "ownership", "private", "https://x", "analyst")
    assert not write_field(session, source, "ownership", "private", "https://x", "analyst")
    assert write_field(session, source, "ownership", "partisan", "https://y", "analyst")
    assert [(h.old_value, h.new_value) for h in added] == [
        (None, "private"),
        ("private", "partisan"),
    ]


# --- public posts ---------------------------------------------------------------------------


def config(**values: Any) -> SourceConfig:
    base = {"id": "social-test", "language": "ar", "reliability": "F", "fulltext": "allowed"}
    return complete(SourceConfig.model_validate({**base, "license": "public", **values}))


def context(handler: Any) -> Any:
    settings = Settings(domain_min_interval_s=0)
    return build_context(
        settings, MemoryObjectStore(), transport=httpx.MockTransport(handler), sleep=lambda s: None
    )


PAGE = """<div class="tgme_widget_message" data-post="canal_x/7">
<div class="tgme_widget_message_text">أعلنت الوزارة عن افتتاح الطريق<br/>تفاصيل أخرى</div>
<a class="tgme_widget_message_date"><time datetime="2026-12-24T10:00:00+00:00"></time></a></div>
<div class="tgme_widget_message" data-post="canal_x/8">
<a class="tgme_widget_message_date"><time datetime="2026-12-24T10:05:00+00:00"></time></a></div>
<div class="tgme_widget_message" data-post="autre/9"><div class="tgme_widget_message_text">
un autre canal inséré dans la page</div>
<a class="tgme_widget_message_date"><time datetime="2026-12-24T10:06:00+00:00"></time></a></div>"""


def test_telegram_reads_the_public_page_only() -> None:
    cfg = config(kind="telegram", params={"channel": "canal_x"})
    assert missing(cfg) == [] and cfg.source_kind == "réseau social"
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=PAGE)

    (item,) = TelegramConnector(cfg, context(handler)).fetch(None)
    assert item.url == "https://t.me/canal_x/7" and item.metadata["nature"] == "revendication"
    assert item.title == "أعلنت الوزارة عن افتتاح الطريق"
    assert asked == ["/robots.txt", "/s/canal_x"]
    private = context(lambda r: httpx.Response(404 if r.url.path == "/robots.txt" else 302))
    with pytest.raises(ValueError, match="no public preview"):
        list(TelegramConnector(cfg, private).fetch(None))


def test_connectors_without_their_key_are_disabled_and_say_so() -> None:
    settings = Settings(imap_password="", telegram_api_hash="")
    mail = config(kind="imap_newsletter", mailbox_label="x", allowed_senders=["@a.org"])
    api = config(
        kind="telegram",
        auth_type="api_key",
        secret_ref="TELEGRAM_API_HASH",
        params={"channel": "canal_x", "mode": "telethon"},
    )
    assert blocked_reason(mail, settings) == "disabled_missing_credentials"
    assert blocked_reason(api, settings) == "disabled_missing_credentials"


def post(text: str, did: str = "did:plc:abc", **record: Any) -> str:
    commit = {
        "operation": "create",
        "rkey": "r1",
        "record": {"text": text, "langs": ["fr"], **record},
    }
    return json.dumps({"did": did, "time_us": 1_798_000_000_000_000, "commit": commit})


def test_bluesky_keeps_matching_posts_and_archives_only_them() -> None:
    cfg = config(
        kind="bluesky", params={"keywords": ["Algérie", "mali"], "accounts": ["did:plc:vip"]}
    )
    ctx = context(lambda r: httpx.Response(404))
    connector = BlueskyConnector(cfg, ctx)
    long = "Le gouvernement annonce une réunion en Algerie avec plusieurs partenaires demain"
    connector.stream = lambda url, seconds: [  # type: ignore[method-assign,assignment]
        post(long),
        post("Une normalité retrouvée dans la ville après plusieurs jours de pluie intense."),
        post(long, reply={"parent": {}}),
        post("Bonjour", did="did:plc:vip"),
        '{"kind": "identity"}',
        "not json",
    ]
    items = list(connector.fetch(None))
    assert [i.metadata["followed_account"] for i in items] == [False, True]
    assert len({i.raw_ref for i in items}) == 1
    raw = ctx.store.get(items[0].raw_ref).decode("utf-8")
    assert raw.count("\n") == 1 and "normalit" not in raw


# --- places ---------------------------------------------------------------------------------


def test_countries_missing_from_the_first_table_are_read() -> None:
    from synoesis.core.geo import detect_countries
    from synoesis.enrich.geocode import country_named

    assert detect_countries("Nepal flood death toll rose") == ["NP"]
    assert detect_countries("فيضانات نيبال") == ["NP"]
    assert detect_countries("US strikes Iran") == ["US", "IR"]
    assert detect_countries("JOIN US NOW") == [] == detect_countries("tell us more")
    assert detect_countries("Une grenade lancée par Maurice") == []
    named = country_named("Des inondations frappent la Malaisie")
    assert named is not None and (named.country_code, named.precision) == ("MY", "country")
    assert country_named("Le Mali et le Niger ferment la frontière") is None  # which one?


def test_raw_coordinates_get_a_country_but_not_at_sea() -> None:
    from synoesis.enrich.geocode import GeoPoint, near

    town = SimpleNamespace(name="Niono", country_code="ML", lat=14.25, lon=-5.99)
    other = SimpleNamespace(name="Ailleurs", country_code="MR", lat=14.4, lon=-6.1)
    rows: list[Any] = [town, other]
    session: Any = SimpleNamespace(scalars=lambda _: SimpleNamespace(all=lambda: rows))
    raw = GeoPoint("source coordinates", 14.4, -6.1, None, "point")
    assert near(session, raw, ["ML"]).country_code == "ML"  # the record names Mali
    assert near(session, raw, []).country_code == "MR"
    assert (near(session, raw, []).lat, near(session, raw, []).precision) == (14.4, "point")
    rows.clear()
    assert near(session, raw, []).country_code is None


def test_exact_coordinates_win_over_the_country_named() -> None:
    from synoesis.enrich.geocode import GeoPoint, claim_place

    exact = GeoPoint("Sikasso", 11.3, -5.7, "ML", "point")
    assert claim_place("Conflict in Sikasso region, Mali", exact) is exact
    city = GeoPoint("Paris", 48.8, 2.3, "FR", "city")
    other = claim_place("Des inondations frappent la Malaisie", city)
    assert other is not None and other.country_code == "MY"
    assert claim_place("Rien de nommé", city) is city
