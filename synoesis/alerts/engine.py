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
    entity_ids: list[str] | None = None,
    confidence: float | None = None,
) -> bool:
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
    watched = {str(item) for item in (getattr(watchlist, "entity_ids", None) or [])}
    entity_hit = bool(watched) and bool(watched & {str(item) for item in (entity_ids or [])})
    category_hit = bool(watchlist.categories) and category in watchlist.categories
    geo_configured = bool(watchlist.countries or watchlist.bbox or watchlist.zones)
    logic = next(
        (
            rule
            for rule in (getattr(watchlist, "rules", None) or [])
            if rule.get("op") in {"and", "or"}
        ),
        None,
    )
    if logic:
        checks = {
            "country": bool(watchlist.countries) and country in (watchlist.countries or []),
            "zone": geo,
            "category": category_hit,
            "keyword": keyword_hit,
            "entity": entity_hit,
            "confidence": confidence is not None
            and confidence >= float((watchlist.thresholds or {}).get("min_confidence") or 0),
        }
        configured = {
            "country": bool(watchlist.countries),
            "zone": bool(watchlist.bbox or watchlist.zones),
            "category": bool(watchlist.categories),
            "keyword": bool(watchlist.keywords),
            "entity": bool(getattr(watchlist, "entity_ids", None)),
            "confidence": "min_confidence" in (getattr(watchlist, "thresholds", None) or {}),
        }
        flags = [
            checks.get(str(name), False)
            for name in logic.get("clauses") or []
            if configured.get(str(name))
        ]
        if not flags:
            return False
        return all(flags) if logic.get("op") == "and" else any(flags)
    # A zone or a country is enough. Category narrows a watchlist only when no zone is set.
    if geo_configured and (geo or entity_hit):
        return True
    if keyword_hit or entity_hit:
        return True
    if not geo_configured and category_hit and not watchlist.keywords:
        return True
    return False


def cooled_down(last: datetime | None, minutes: int, now: datetime | None = None) -> bool:
    if last is None:
        return True
    now = now or datetime.now(UTC)
    return now - last >= timedelta(minutes=minutes)


def anomaly_confirms_event(_anomaly_only: bool) -> bool:
    """A signal anomaly is an inference and never confirms an event by itself."""
    return False
