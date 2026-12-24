"""Reference band of a daily series: mean and spread of the 8 weeks before each day."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import fmean, pstdev

BAND_DAYS = 56
MIN_DAYS = 28  # below this, no band is drawn: the history does not support one


@dataclass(frozen=True)
class Band:
    mean: float
    low: float
    high: float


def day_band(counts: Mapping[date, int], day: date, floor: date) -> Band | None:
    """`counts` holds the days with events; a day after `floor` that is absent counts 0."""
    start = max(floor, day - timedelta(days=BAND_DAYS))
    days = (day - start).days
    if days < MIN_DAYS:
        return None
    values = [counts.get(start + timedelta(days=i), 0) for i in range(days)]
    mean, spread = fmean(values), pstdev(values)
    return Band(round(mean, 2), round(max(0.0, mean - spread), 2), round(mean + spread, 2))


def week_band(counts: Mapping[date, int], week: date, floor: date) -> Band | None:
    weeks = [week - timedelta(weeks=i) for i in range(1, 9)]
    values = [counts.get(w, 0) for w in weeks if w >= floor]
    if len(values) < MIN_DAYS // 7:
        return None
    mean, spread = fmean(values), pstdev(values)
    return Band(round(mean, 2), round(max(0.0, mean - spread), 2), round(mean + spread, 2))
