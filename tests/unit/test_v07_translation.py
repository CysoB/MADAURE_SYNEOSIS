"""Translations of v0.7: prepared headlines, doubt kept from one step to the next."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from synoesis.enrich import tasks
from synoesis.processing import mt
from synoesis.processing.headlines import prepare
from synoesis.processing.translation import TranslationService


def test_headlines_lose_what_the_models_never_met() -> None:
    assert prepare("«Небезпека»: МЗС Фінляндії", "uk") == (
        '"Небезпека": Міністерство закордонних справ Фінляндії'
    )
    assert prepare("[속보] 北, 미사일 발사(종합)", "ko") == "북한, 미사일 발사"
    assert prepare("「北京」", "zh") == "「北京」"  # its own model knows these marks


class _Engine:
    def __init__(self, scores: dict[str, float]) -> None:
        self.scores, self.closed = scores, 0

    def scored(self, name: str, texts: list[str], source: str, target: str) -> Any:
        return [f"{target}:{t}" for t in texts], [self.scores[name]] * len(texts)

    def close(self) -> None:
        self.closed += 1


@pytest.mark.parametrize(("first", "status"), [(-0.3, "ok"), (-1.4, "to_check")])
def test_a_doubt_on_the_english_step_stays_on_the_french_one(
    monkeypatch: pytest.MonkeyPatch, first: float, status: str
) -> None:
    saved: list[dict[str, Any]] = []
    monkeypatch.setattr("synoesis.processing.translation.lookup", lambda *a: {})
    monkeypatch.setattr(
        "synoesis.processing.translation.save_rows", lambda session, rows: saved.extend(rows)
    )
    engine = _Engine({mt.NLLB: first, "opus-mt-en-fr": -0.2})
    settings = SimpleNamespace(translate_min_similarity=0.0)
    service = TranslationService(settings, engine)  # type: ignore[arg-type]
    found = service.translate(None, ["제목"], "ko", "fr")  # type: ignore[arg-type]
    assert found["제목"].status == status
    assert {r["target"]: r["status"] for r in saved} == {"en": status, "fr": status}


class _Same:
    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]


def test_a_new_headline_never_loses_a_number() -> None:
    document = SimpleNamespace(meta={"translations": {"fr": {"status": "to_check"}}})
    kept = tasks.apply_headline(document, "3명 사망", "Des morts", "Dead", "m", _Same())  # type: ignore[arg-type]
    assert kept is False
    assert document.meta["translations"]["fr"] == {"status": "to_check"}
