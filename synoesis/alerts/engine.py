"""Deterministic alert rules. An LLM never decides whether an alert fires."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from synoesis.core.models import Watchlist


@dataclass(frozen=True)
class Candidate:
    rule: str
    severity: str
    dedup_key: str
    group_key: str
    title: str
    body: str
    payload: dict[str, Any]


def in_bbox(lon: float | None, lat: float | None, bbox: list[float] | None) -> bool:
    if lon is None or lat is None or not bbox or len(bbox) != 4:
        return False
    west, south, east, north = bbox
    return west <= lon <= east and south <= lat <= north


def matches_watchlist(
    watchlist: Watchlist,
    *,
    country: str | None,
    category: str | None,
    title: str,
    lon: float | None = None,
    lat: float | None = None,
) -> bool:
    if watchlist.categories and category not in watchlist.categories:
        return False
    hay = title.lower()
    keyword_hit = bool(watchlist.keywords) and any(k.lower() in hay for k in watchlist.keywords)
    geo = False
    if watchlist.countries and country in watchlist.countries:
        geo = True
    if in_bbox(lon, lat, watchlist.bbox):
        geo = True
    for zone in watchlist.zones or []:
        if in_bbox(lon, lat, zone.get("bbox")):
            geo = True
    if watchlist.keywords and keyword_hit:
        return True
    return geo


def cooled_down(last: datetime | None, minutes: int, now: datetime | None = None) -> bool:
    if last is None:
        return True
    now = now or datetime.now(UTC)
    return now - last >= timedelta(minutes=minutes)


def anomaly_confirms_event(_anomaly_only: bool) -> bool:
    """A signal anomaly is an inference and never confirms an event by itself."""
    return False
