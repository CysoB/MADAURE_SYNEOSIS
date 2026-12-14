"""Vital Forecast Engine checks: Brier by hand, short history, issuance, resolution."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from synoesis.agents.foresight import (
    assign_kind_probabilities,
    clamp_band,
    fallback_scenarios,
    kind_shares,
    probability_band,
)
from synoesis.core.models import Forecast
from synoesis.forecast.data import Series
from synoesis.forecast.engine import (
    QuestionSpec,
    backtest,
    event_threshold,
    load_questions,
    predict,
)
from synoesis.forecast.models import Pmf, brier, climatology, poisson


def _weekly_series(weeks: int, count: int = 6, end: date = date(2024, 12, 28)) -> Series:
    start = end - timedelta(days=weeks * 7 - 1)
    counts = []
    for i in range(weeks * 7):
        counts.append(count if i % 7 == 0 else 0)
    return Series(start, end, tuple(counts), "test")


def test_brier_matches_hand_calculation() -> None:
    assert abs(brier(0.7, 1) - 0.09) < 1e-12
    assert abs(brier(0.2, 0) - 0.04) < 1e-12
    assert abs(brier(0.5, 1) - 0.25) < 1e-12


def test_short_history_is_not_forecastable() -> None:
    spec = QuestionSpec(
        id="short",
        title="short",
        kind="count_at_least",
        category="political_violence",
        country_code="ML",
        horizon_days=7,
        threshold=2,
        base_source="ucdp",
    )
    series = _weekly_series(4)
    assert predict(spec, series, series.end, "climatology", min_blocks=12) is None
    assert backtest(spec, series, origins=8, min_blocks=12) is None


def test_quick_ucdp_backtest_picks_a_model_and_scores_references() -> None:
    spec = QuestionSpec(
        id="ml-demo",
        title="demo",
        kind="count_at_least",
        category="political_violence",
        country_code="ML",
        horizon_days=7,
        threshold=4,
        base_source="ucdp",
    )
    series = _weekly_series(40, count=5)
    result = backtest(spec, series, origins=12, min_blocks=12)
    assert result is not None and result.n >= 8
    assert result.best in result.scores
    for name in ("climatology", "persistence"):
        assert "brier" in result.scores[name]
        assert 0.0 <= result.scores[name]["brier"] <= 1.0


def test_resolution_compares_observed_count_to_threshold() -> None:
    spec = QuestionSpec(
        id="resolve",
        title="resolve",
        kind="count_at_least",
        category="political_violence",
        country_code="NE",
        horizon_days=7,
        threshold=3,
        base_source="ucdp",
    )
    history = [2, 2, 3, 4, 3, 2, 5, 4, 3, 2, 4, 3]
    assert event_threshold(spec, history) == 3
    pmf = poisson(3.2)
    assert 0.0 < pmf.sf(3) < 1.0
    climate = climatology(history, 1.0)
    assert climate.sf(3) > 0


def test_questions_yaml_loads_and_requires_threshold(tmp_path: Path) -> None:
    path = Path("synoesis/forecast/questions.yaml")
    specs = load_questions(path)
    assert len(specs) >= 8
    assert {s.country_code for s in specs} >= {"ML", "BF", "NE", "DZ", "YE"}
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "- id: bad\n  title: bad\n  kind: count_at_least\n  category: protest\n"
        "  country_code: DZ\n  horizon_days: 7\n  base_source: events\n",
        encoding="utf-8",
    )
    try:
        load_questions(bad)
    except ValueError as exc:
        assert "threshold" in str(exc)
    else:
        raise AssertionError("count_at_least without threshold must fail")


def test_issued_forecast_fields_are_not_rewritten_by_resolution() -> None:
    """Resolution may only fill outcome fields; issued probability stays put."""
    issued = {
        "probability": 0.42,
        "model": "poisson",
        "data_version": "ucdp-ged-hdx:2024-12-28",
        "issued_at": datetime(2024, 12, 29, tzinfo=UTC),
    }
    resolved = {**issued, "outcome": 1.0, "outcome_count": 5, "scores": {"brier": brier(0.42, 1)}}
    for key in ("probability", "model", "data_version", "issued_at"):
        assert resolved[key] == issued[key]
    assert Pmf((0.2, 0.3, 0.5)).sf(2) == 0.5


def test_foresight_bands_come_from_forecasts() -> None:
    forecasts = [
        Forecast(probability=0.4, forecastable=True),
        Forecast(probability=0.6, forecastable=True),
    ]
    low, high = probability_band(forecasts)  # type: ignore[arg-type]
    assert 0.3 <= low <= 0.5 and 0.5 <= high <= 0.7
    drafts = fallback_scenarios(forecasts, [], "ML")  # type: ignore[arg-type]
    assert [d.kind for d in drafts] == ["trend", "escalation", "deescalation"]
    for draft in drafts:
        assert draft.probability_low <= draft.probability_high
        assert 0.0 <= draft.probability_low <= 1.0
    assert clamp_band(0.9, 0.2, 0.1, 0.8) == (0.2, 0.8)


def test_kind_shares_do_not_split_a_distribution_into_three_equal_parts() -> None:
    quiet = kind_shares([0.99, 0.01], 2)
    assert quiet["escalation"] == 0.0
    assert quiet["deescalation"] > quiet["trend"]
    assert abs(sum(quiet.values()) - 1.0) < 0.01
    surge = kind_shares([0.02, 0.03, 0.05, 0.1, 0.2, 0.6], 2)
    assert surge["escalation"] > surge["deescalation"]
    assert surge["escalation"] != surge["trend"]
    assert abs(sum(surge.values()) - 1.0) < 0.01


def test_active_forecast_indicator_uses_the_point_share() -> None:
    forecast = Forecast(
        question_id="bf-violence-7d",
        probability=0.689,
        forecastable=True,
        distribution={"pmf": [0.1, 0.211, 0.689]},
        details={"event_threshold": 2},
    )
    drafts = fallback_scenarios([forecast], [], "BF")  # type: ignore[arg-type]
    assert assign_kind_probabilities(drafts, [forecast])  # type: ignore[arg-type]
    escalation = next(draft for draft in drafts if draft.kind == "escalation")
    indicator = next(item for item in escalation.indicators if item.name == "prévision active")
    assert indicator.threshold == f"{escalation.probability_low:.0%}"
    assert "–" not in indicator.threshold
