"""Free sentences, competing hypotheses and structured assessment."""

from __future__ import annotations

from typing import Any

import pytest
from test_t2_security import LIMITS, PLAN, WordNli, ev, investigator

from synoesis.agents.t2.ach import AchMatrix, CellEdit, assess, edit, score
from synoesis.agents.t2.grounding import ground, split_sentences
from synoesis.agents.t2.plan import InvestigationPlan, PlanError, validate_plan, with_critics
from synoesis.agents.t2.protocol import Evidence, T2Claim
from synoesis.agents.verification import Verifier
from synoesis.analysis.estimative import NO_PROBABILITY, find_terms, term
from synoesis.retrieval.hybrid_search import SearchFilters


def claim(text: str, verdict: Any = "supported", ids: list[str] | None = None) -> T2Claim:
    return T2Claim(
        text=text, evidence_ids=ids or ["e1"], epistemic_status="reported_claim", verdict=verdict
    )


def test_a_sentence_without_a_supported_assertion_does_not_survive() -> None:
    claims = [claim("Niger closed its border with Benin"), claim("Rome cancelled talks", "weak")]
    text = (
        "Niger closed its border with Benin. The army denied every accusation yesterday. "
        "Rome cancelled talks. Niger closed its border after new protests."
    )
    found = ground(text, claims, Verifier(WordNli()))
    assert [(s.text, s.status) for s in found.sentences] == [
        ("Niger closed its border with Benin.", "supported"),
        ("Niger closed its border after new protests.", "unverified"),
    ]
    assert found.sentences[0].claims == [0]
    # "Rome cancelled talks" only has a weak assertion behind it: that is not enough.
    assert len(found.removed) == 2
    assert found.text.endswith("[non vérifiée]")


def test_nothing_verified_means_nothing_said() -> None:
    assert ground("Anything goes.", [claim("x", "weak")], Verifier(WordNli())).sentences == []
    assert split_sentences("Un. Deux phrases ici. هذه جملة. وهذه أخرى؟ نعم هنا") != []


def test_critics_are_whitelisted_unique_and_added_by_code() -> None:
    plan = InvestigationPlan.model_validate(PLAN)
    full = with_critics(plan, LIMITS)
    assert [s.agent for s in full.steps] == ["research", "contradictor", "hypotheses"]
    assert with_critics(full, LIMITS) == full
    twice = full.model_copy(
        update={"steps": [*full.steps, full.steps[1].model_copy(update={"id": "again"})]}
    )
    with pytest.raises(PlanError):
        validate_plan(twice, LIMITS)
    stray = full.steps[1].model_copy(update={"tools": ["graph_path"]})
    with pytest.raises(PlanError):
        validate_plan(full.model_copy(update={"steps": [full.steps[0], stray]}), LIMITS)


def test_the_matrix_only_holds_cells_citing_collected_evidence() -> None:
    events: list[tuple[str, dict[str, Any]]] = []
    evidence = [ev("c1", "Algeria signed a gas deal with Italy on Friday.", reliability="B")]
    result = investigator(evidence, events).run("Quel accord ?", SearchFilters())
    assert result.ach is not None and result.assessment is not None
    assert {c.evidence_id for c in result.ach.cells} == {"c1"}
    assert [(h.id, h.inconsistent, h.rank) for h in result.ach.hypotheses] == [
        ("H1", 0, 1),
        ("H2", 1, 2),
    ]
    # The model wrote "very likely" in a hypothesis: the term is not its to choose.
    assert not any("likely" in t for h in result.ach.hypotheses for t in find_terms(h.text))
    assert result.assessment.judgements[0].probability is None
    assert result.assessment.judgements[0].term == NO_PROBABILITY
    kinds = [k for k, _ in events]
    assert kinds.index("ach") < kinds.index("assessment") < kinds.index("answer")


def test_probability_comes_from_the_cited_forecast_only() -> None:
    forecast = Evidence(id="f1", kind="forecast", text="p", probability=0.7, tainted=False)
    found = assess([claim("Violence", ids=["f1"])], {"f1": forecast}, None, [], [], ["", "Manque"])
    assert found.judgements[0].probability == 0.7
    assert found.judgements[0].term == term(0.7)
    assert found.gaps == ["Manque"]


def test_an_empty_cell_is_not_a_neutral_one_and_edits_recount() -> None:
    matrix = score(
        AchMatrix.model_validate(
            {
                "hypotheses": [{"id": "H1", "text": "a"}, {"id": "H2", "text": "b"}],
                "evidence": [{"id": "e1", "title": "t", "text": "t"}],
                "cells": [{"evidence_id": "e1", "hypothesis_id": "H1", "relation": "inconsistent"}],
            }
        )
    )
    h2 = matrix.hypotheses[1]
    assert (h2.neutral, h2.unread, h2.rank) == (0, 1, None)
    change = CellEdit(evidence_id="e1", hypothesis_id="H2", relation="consistent")
    edited = edit(matrix, change)
    assert [h.rank for h in edited.hypotheses] == [2, 1]
    assert edited.cells[-1].edited_by == "analyst"
    with pytest.raises(ValueError):
        edit(matrix, change.model_copy(update={"evidence_id": "nope"}))
