"""Poisson surprise: how unlikely is the count observed in the last window, given the base
rate of the previous days? Replaces the v0.2 ratio, which exploded on short histories."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

SurpriseStatus = Literal["unusual", "normal", "insufficient_history"]


def poisson_sf(k: int, lam: float) -> float:
    """P(X >= k) for X ~ Poisson(lam)."""
    if k <= 0:
        return 1.0
    if lam <= 0:
        return 0.0
    # 1 - P(X <= k-1), summed in log space for stability.
    term = math.exp(-lam)
    cdf = term
    for i in range(1, k):
        term *= lam / i
        cdf += term
    return max(0.0, min(1.0, 1.0 - cdf))


@dataclass(frozen=True)
class Surprise:
    count: int
    expected: float
    p_value: float
    surprise: float  # 1 - p_value
    history_days: float
    status: SurpriseStatus


def assess(
    count: int,
    history_total: int,
    history_days: float,
    window_hours: float,
    *,
    min_history_days: float = 7,
    min_events: int = 3,
    threshold: float = 0.99,
) -> Surprise:
    """`history_total` events seen over `history_days` before the window.

    The base rate is smoothed (+0.5 event) so a zone never seen before is not "infinitely"
    surprising. Below `min_history_days` the answer is `insufficient_history`, never an alert.
    """
    days = max(history_days, 0.0)
    expected = (history_total + 0.5) / max(days, 1.0) * window_hours / 24
    p_value = poisson_sf(count, expected)
    surprise = round(1 - p_value, 6)
    if days < min_history_days:
        status: SurpriseStatus = "insufficient_history"
    elif count >= min_events and surprise >= threshold:
        status = "unusual"
    else:
        status = "normal"
    return Surprise(count, round(expected, 3), round(p_value, 6), surprise, round(days, 1), status)
