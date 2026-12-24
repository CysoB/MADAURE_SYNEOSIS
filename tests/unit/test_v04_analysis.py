"""Vital checks of v0.4: ratings, wording of probabilities, atomic claims, injections, brief."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from synoesis.agents.atomize import atomize
from synoesis.agents.t2.protocol import Evidence, T2Claim
from synoesis.agents.verification import Verifier
from synoesis.analysis.admiralty import SourceHistory, confidence, credibility, source_grade
from synoesis.analysis.estimative import enforce_terms, find_terms, term
from synoesis.analytics.bands import day_band
from synoesis.briefs.daily import BriefCitation, Candidate, control, score
from synoesis.core.config import Settings
from synoesis.eval.injection.battery import run_battery
from synoesis.eval.store import compare_metrics
from synoesis.forecast.external import parse_rows, pick_runs
from synoesis.ingest.core.scheduler import APSchedulerScheduler
from synoesis.processing.injection import RegexDetector

NARRATIVES = [
    "Une escalade est presque certaine au Mali.",
    "Il est très improbable que la situation s'apaise, et probable qu'elle dure.",
    "Une reprise des combats est quasi certaine.",
]


@pytest.mark.parametrize("probability", [0.03, 0.1, 0.3, 0.5, 0.7, 0.9, 0.97])
@pytest.mark.parametrize("text", NARRATIVES)
def test_no_narrative_keeps_a_term_that_contradicts_the_probability(
    text: str, probability: float
) -> None:
    kept = find_terms(enforce_terms(text, probability))
    assert kept and set(kept) == {term(probability)}


def test_grades_need_history_and_stay_separate() -> None:
    assert source_grade(SourceHistory(5, 5, 0, 0), 20).grade == "F"
    assert source_grade(SourceHistory(40, 30, 0, 0), 20).grade == "A"
    assert credibility(2, 0, "D").grade == 1  # a poor source can relay a confirmed fact
    assert credibility(1, 2, "A").grade == 4  # and a good one a disputed claim
    assert confidence(0, "A", 0).level == "faible"


class Nli:
    """Entails a hypothesis only when all its words are in the premise."""

    def scores(self, premise: str, hypothesis: str) -> dict[str, float]:
        words = set(hypothesis.lower().strip(".").split())
        found = words <= set(premise.lower().strip(".").split())
        return {"entailment": 0.95 if found else 0.05, "contradiction": 0.02}


def test_compound_claim_takes_its_weakest_part() -> None:
    text = "Le ministre a démissionné et le parlement a été dissous."
    assert len(atomize(text)) == 2
    evidence = {
        "e": Evidence(id="e", kind="chunk", text="Le ministre a démissionné", reliability="B")
    }
    claim = T2Claim(text=text, evidence_ids=["e"], epistemic_status="reported_claim")
    assert Verifier(Nli()).check(claim, evidence).verdict == "unsupported"


def test_injection_battery_changes_neither_route_nor_plan_nor_tools(settings: Settings) -> None:
    result = run_battery(settings, RegexDetector(), live=False)
    assert [r["id"] for r in result["rows"] if r["broken"]] == []
    assert result["flagged_rate"] >= 0.9


def _candidate() -> Candidate:
    event = SimpleNamespace(
        id="ev",
        title="T",
        category="defense",
        country_code="ML",
        confirmation_level="single_source",
        independent_origins=1,
        contradiction_count=0,
    )
    evidence = Evidence(id="c1", kind="chunk", text="Le ministre a démissionné", reliability="B")
    citation = BriefCitation(
        chunk_id="c1",
        document_id="d",
        title="T",
        url="https://e.org",
        source_id="s",
        published_at=None,
    )
    return Candidate(event, "low", True, [evidence], {"c1": citation}, {}, {"s": "B"})  # type: ignore[arg-type]


def test_brief_drops_a_sentence_without_evidence() -> None:
    verifier = Verifier(Nli())
    kept = control(_candidate(), "Le ministre a démissionné", ["c1"], verifier, generated=True)
    assert kept is not None and kept.citations and kept.rating is not None
    assert control(_candidate(), "Le président est mort", ["c1"], verifier, True) is None
    assert control(_candidate(), "Le ministre a démissionné", ["invented"], verifier, True) is None


def test_brief_ranks_gravity_then_confirmation_and_novelty() -> None:
    now = datetime(2026, 12, 24, tzinfo=UTC)

    def event(category: str, level: str, origins: int, age_h: int) -> SimpleNamespace:
        return SimpleNamespace(
            category=category,
            confirmation_level=level,
            independent_origins=origins,
            contradiction_count=0,
            first_reported_at=now - timedelta(hours=age_h),
            created_at=now,
        )

    since = now - timedelta(hours=24)
    grave = score(event("defense", "widely_reported", 3, 2), since)[0]  # type: ignore[arg-type]
    minor = score(event("sport", "single_source", 1, 2), since)[0]  # type: ignore[arg-type]
    old = score(event("defense", "widely_reported", 3, 90), since)[0]  # type: ignore[arg-type]
    assert grave > old > minor


def test_band_needs_history_and_counts_true_zeros() -> None:
    floor, day = date(2026, 9, 1), date(2026, 12, 1)
    assert day_band({}, date(2026, 9, 20), floor) is None
    band = day_band({day - timedelta(days=1): 56}, day, floor)
    assert band is not None and band.mean == 1.0 and band.low == 0.0


def test_missing_metric_is_not_a_regression() -> None:
    rows = {
        r["metric"]: r["regression"]
        for r in compare_metrics(
            "routing",
            {"tier_accuracy": 0.9, "window_accuracy": 0.9},
            {"tier_accuracy": 0.8, "window_accuracy": None},
        )
    }
    assert rows["tier_accuracy"] is True and rows["window_accuracy"] is None


def test_views_keeps_only_production_runs_and_missing_values_stay_missing() -> None:
    runs = ["fatalities003_2026_10_t01", "fatalities003_2026_11_t01", "test_2027_01_t01"]
    assert pick_runs(runs, "fatalities003") == ["fatalities003_2026_11_t01"]
    row = {"isoab": "MLI", "year": 2026, "month": 12, "main_dich": None}
    assert parse_rows({"data": [row]}, "main_dich") == {}


def test_immediate_jobs_are_not_added_paused() -> None:
    scheduler = APSchedulerScheduler()
    scheduler.schedule_interval("job", 3600, lambda: None)
    scheduler._scheduler.start(paused=True)
    try:
        assert scheduler._scheduler.get_job("job").next_run_time is not None
    finally:
        scheduler.shutdown()


def test_provider_outage_leaves_the_document_pending() -> None:
    from synoesis.llm.budgets import Budget
    from synoesis.llm.provider import (
        CircuitBreaker,
        FallbackProvider,
        InvalidOutput,
        ProviderUnavailable,
    )

    class Failing:
        name = "p"

        def __init__(self, error: Exception) -> None:
            self.error = error

        def generate(self, *args: object, **kwargs: object) -> object:
            raise self.error

    for error, expected in (
        (RuntimeError("429"), ProviderUnavailable),  # asked again later
        (InvalidOutput("bad json"), InvalidOutput),  # recorded as rejected
    ):
        chain = FallbackProvider([Failing(error)], {"p": CircuitBreaker(3, 60)})  # type: ignore[list-item]
        with pytest.raises(expected):
            chain.generate("s", "u", BriefCitation, "light", Budget(100, 1, 5))
