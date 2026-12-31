"""Ways of answering chosen by code (B1)."""

from __future__ import annotations

import pytest

from synoesis.agents.router import route


@pytest.mark.parametrize(
    ("question", "flow"),
    [
        ("Que se passe-t-il au Mali ?", "state"),
        ("Combien de documents par pays cette semaine ?", "sql"),
        ("Qui est derrière l'attaque de Tillabéri ?", "judgment"),
        ("Who ordered the strike on the port?", "judgment"),
        ("Fais un profil du Niger", "country_profile"),
        ("Chronologie des événements au Soudan depuis un mois", "timeline"),
        ("Compare la situation au Mali et au Niger", "compare"),
        ("Résume les négociations entre l'Iran et les États-Unis", "research"),
    ],
)
def test_the_question_alone_chooses_the_way_of_answering(question: str, flow: str) -> None:
    found = route(question)
    assert found.flow == flow
    if flow == "judgment":
        assert found.tier.value == "T2"
