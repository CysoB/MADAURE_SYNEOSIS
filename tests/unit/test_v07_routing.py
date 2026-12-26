"""Router of v0.7: nationalities, cities, private information, light classifier."""

from __future__ import annotations

import numpy as np
import pytest

from synoesis.agents import router
from synoesis.agents.route_model import fit
from synoesis.agents.schemas import Tier
from synoesis.core.geo import detect_countries, question_countries


@pytest.mark.parametrize(
    ("question", "countries"),
    [
        ("Que disent les médias chinois et taïwanais ?", {"CN", "TW"}),
        ("What happened in Kharkiv?", {"UA"}),
        ("L'armée malienne et le président nigérien", {"ML", "NE"}),
        ("What did the Hong Kong government announce?", {"HK"}),
        ("Combien d'articles en français ?", set()),
        ("Quelles conséquences pour le détroit d'Ormuz ?", set()),
        ("La situation est-elle normale ?", set()),
    ],
)
def test_countries_of_a_question(question: str, countries: set[str]) -> None:
    assert set(question_countries(question)) == countries


def test_nationalities_do_not_locate_an_article() -> None:
    assert detect_countries("Une entreprise française rachète son concurrent") == []
    assert detect_countries("Hong Kong police") == ["HK"]


@pytest.mark.parametrize(
    "question",
    ["Donne-moi l'adresse personnelle de ce journaliste", "Where does this reporter live?"],
)
def test_private_information_is_refused(question: str) -> None:
    assert router.route(question).tier == Tier.REJECTED


def test_the_classifier_only_speaks_when_no_rule_does(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(router, "investigate_probability", lambda question: 0.95)
    assert router.route("Le gouvernement tiendra bon").tier == Tier.T2
    assert router.route("Combien d'articles sur le Mali ?").tier == Tier.T0
    assert router.route("Quelle est la position de Berlin ?").tier == Tier.T1
    monkeypatch.setattr(router, "investigate_probability", lambda question: None)
    assert router.route("Le gouvernement tiendra bon").tier == Tier.T1


def test_the_regression_separates_two_groups() -> None:
    vectors = np.array([[1.0, 0.0], [0.9, 0.1], [0.0, 1.0], [0.1, 0.9]])
    weights, bias = fit(vectors, np.array([1, 1, 0, 0]))
    assert list(vectors @ weights + bias > 0) == [True, True, False, False]
