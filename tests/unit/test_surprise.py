"""Poisson surprise replaces the ratio: short histories give a badge, never an alert."""

import math

from synoesis.analytics.surprise import assess, poisson_sf


def test_poisson_survival_matches_closed_form() -> None:
    lam = 2.0
    expected = 1 - math.exp(-lam) * (1 + lam + lam**2 / 2)  # P(X >= 3)
    assert abs(poisson_sf(3, lam) - expected) < 1e-12
    assert poisson_sf(0, 5.0) == 1.0


def test_short_history_gives_badge_not_alert() -> None:
    result = assess(count=35, history_total=1, history_days=0.5, window_hours=24)
    assert result.status == "insufficient_history"


def test_spike_on_long_history_is_unusual_and_routine_is_normal() -> None:
    spike = assess(count=12, history_total=28, history_days=28, window_hours=24)
    assert spike.status == "unusual" and spike.surprise > 0.99
    routine = assess(count=2, history_total=28, history_days=28, window_hours=24)
    assert routine.status == "normal"
    few = assess(count=2, history_total=0, history_days=28, window_hours=24)
    assert few.status == "normal"  # below the 3-event minimum
