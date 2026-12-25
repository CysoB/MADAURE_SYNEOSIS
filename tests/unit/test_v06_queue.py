"""Investigations wait for the quota and resume at the next step."""

from datetime import UTC, datetime, timedelta

import pytest

from synoesis.agents.t2.investigation import QuotaPause
from synoesis.agents.t2.plan import PlanError
from synoesis.llm.capacity import wait_for
from synoesis.llm.provider import LLMError
from synoesis.llm.quota import ModelState
from synoesis.retrieval.hybrid_search import SearchFilters
from tests.unit import test_t2_security as t2

NOW = datetime(2026, 12, 25, 12, tzinfo=UTC)


def _state(left: int | None, limit: int = 1000, paused_h: float = 0) -> ModelState:
    until = NOW + timedelta(hours=paused_h) if paused_h else None
    return ModelState(
        "groq", "m", limit_requests=limit, remaining_requests=left, observed_at=NOW,
        paused_until=until,
    )  # fmt: skip


def test_enough_requests_over_the_route_start_now():
    assert wait_for([_state(5), _state(4)], 8, NOW) is None
    assert wait_for([_state(None)], 8, NOW) is None  # never observed: tried


def test_missing_requests_give_an_estimated_start():
    at = wait_for([_state(0, limit=1000)], 10, NOW)
    assert at is not None and timedelta(minutes=14) < at - NOW < timedelta(minutes=15)


def test_a_paused_model_counts_once_its_pause_is_over():
    assert wait_for([_state(50, paused_h=1)], 8, NOW) == NOW + timedelta(hours=1)


def test_a_spent_quota_pauses_then_resumes_without_asking_again():
    saved: dict = {}
    asked: list[str] = []
    spent = {"reporter": True}

    def script(system: str, user: str):
        role = next(
            r for r in ("rival-hypotheses", "supervisor", "reporter", "worker") if r in system
        )
        asked.append(role)
        if role == "reporter" and spent["reporter"]:
            raise LLMError("quota")
        return t2.script(system, user)

    evidence = [t2.ev("c1", "Algeria signed a gas deal with Italy on Friday.", reliability="B")]

    def build(checkpoint):
        inv = t2.investigator(evidence, [], t2.ScriptedProvider(script))
        inv.done, inv.save = dict(checkpoint), saved.update
        inv.deps.quota_wait = lambda: NOW if spent["reporter"] else None
        return inv

    with pytest.raises(QuotaPause):
        build({}).run("Quel accord gazier l'Algérie a-t-elle signé ?", SearchFilters())
    assert set(saved["results"]) >= {"facts"} and "report" not in saved

    asked.clear()
    spent["reporter"] = False
    result = build(saved).run("Quel accord gazier l'Algérie a-t-elle signé ?", SearchFilters())
    assert result.claims and not result.partial
    assert set(asked) == {"reporter", "rival-hypotheses"}  # finished steps are not redone

    altered = {**saved, "plan": {**saved["plan"], "sha256": "0" * 64}}
    with pytest.raises(PlanError):
        build(altered).run("Quel accord gazier l'Algérie a-t-elle signé ?", SearchFilters())
