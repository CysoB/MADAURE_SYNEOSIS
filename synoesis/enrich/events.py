"""Claim -> event attachment and source independence (pure logic, no database).

A claim joins an existing event when the category is compatible, the times are within the
window (+/- 48 h by default), the places are compatible, and the weighted score of shared
entities, text similarity and proximity reaches the threshold. Otherwise it creates an
event. Shared Wikidata/GeoNames entities make the match work across languages.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

ENTITY_WEIGHT, TEXT_WEIGHT, GEO_WEIGHT = 0.4, 0.4, 0.2
EARTH_RADIUS_KM = 6371.0


@dataclass(frozen=True)
class ClaimFeatures:
    category: str
    time: datetime
    lat: float | None
    lon: float | None
    country_code: str | None
    entity_ids: frozenset[uuid.UUID]
    embedding: list[float] | None


@dataclass(frozen=True)
class EventFeatures:
    id: uuid.UUID
    category: str
    time_from: datetime | None
    lat: float | None
    lon: float | None
    country_code: str | None
    entity_ids: frozenset[uuid.UUID]
    embedding: list[float] | None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def cosine(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    va, vb = np.asarray(a), np.asarray(b)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    return max(0.0, float(va @ vb / denom)) if denom else 0.0


def geo_score(claim: ClaimFeatures, event: EventFeatures, max_km: float) -> float | None:
    """1.0 at the same spot, 0 at `max_km`; None means incompatible places."""
    if None not in (claim.lat, claim.lon, event.lat, event.lon):
        km = haversine_km(claim.lat, claim.lon, event.lat, event.lon)  # type: ignore[arg-type]
        if km > max_km:
            return None
        return 1.0 - km / max_km
    if claim.country_code and event.country_code:
        return 0.5 if claim.country_code == event.country_code else None
    return 0.25  # one side has no place: neither proof nor contradiction


def match_score(
    claim: ClaimFeatures, event: EventFeatures, window: timedelta, max_km: float
) -> float:
    """0 when incompatible, else the weighted similarity."""
    if "other" not in (claim.category, event.category) and claim.category != event.category:
        return 0.0
    if event.time_from and abs(claim.time - event.time_from) > window:
        return 0.0
    geo = geo_score(claim, event, max_km)
    if geo is None:
        return 0.0
    union = claim.entity_ids | event.entity_ids
    jaccard = len(claim.entity_ids & event.entity_ids) / len(union) if union else 0.0
    return (
        ENTITY_WEIGHT * jaccard
        + TEXT_WEIGHT * cosine(claim.embedding, event.embedding)
        + GEO_WEIGHT * geo
    )


def best_event(
    claim: ClaimFeatures,
    candidates: list[EventFeatures],
    window: timedelta,
    max_km: float,
    threshold: float,
) -> EventFeatures | None:
    scored = [(match_score(claim, e, window, max_km), e) for e in candidates]
    score, event = max(scored, key=lambda s: s[0], default=(0.0, None))
    return event if event is not None and score >= threshold else None


def confirmation_level(origins: int, publishers: int) -> str:
    """Counts independent origins (syndication clusters), not articles: three outlets
    reprinting one wire dispatch are still a single source."""
    if origins >= 3 and publishers >= 3:
        return "widely_reported"
    return "corroborated" if min(origins, publishers) >= 2 else "single_source"


def related_score(a: EventFeatures, b: EventFeatures, window: timedelta, max_km: float) -> float:
    """Proximity in time and space plus shared entities, for `related_event` edges."""
    if a.time_from and b.time_from and abs(a.time_from - b.time_from) > window:
        return 0.0
    union = a.entity_ids | b.entity_ids
    shared = len(a.entity_ids & b.entity_ids) / len(union) if union else 0.0
    if None not in (a.lat, a.lon, b.lat, b.lon):
        km = haversine_km(a.lat, a.lon, b.lat, b.lon)  # type: ignore[arg-type]
        near = max(0.0, 1.0 - km / max_km)
    else:
        near = 0.5 if a.country_code and a.country_code == b.country_code else 0.0
    return 0.6 * shared + 0.4 * near
