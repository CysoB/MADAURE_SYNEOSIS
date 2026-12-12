"""Geocoding of place mentions against the offline gazetteer.

Disambiguation: a country mentioned in the document outweighs everything (Constantine in
a text about Algeria is the Algerian city), then population, then the kind of place the
NER label asked for. Precision is kept: point (coordinates given by the source), city,
admin1, country.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from synoesis.core.geo import centroid, country_from_name
from synoesis.enrich.gazetteer import Gazetteer, PlaceRow

CONTEXT_BONUS = 1.0
KIND_BONUS = 0.3


@dataclass(frozen=True)
class GeoPoint:
    name: str
    lat: float
    lon: float
    country_code: str | None
    precision: str  # point | city | admin1 | country
    geonameid: int | None = None

    @property
    def key(self) -> str:
        if self.geonameid:
            return f"geo:{self.geonameid}"
        return f"country:{self.country_code}" if self.country_code else f"pt:{self.lat},{self.lon}"


PRECISION_RANK = {"point": 4, "city": 3, "admin1": 2, "country": 1}


def _score(place: PlaceRow, context_countries: list[str], label: str) -> float:
    score = math.log10(place.population + 10) / 10
    if place.country_code in context_countries:
        score += CONTEXT_BONUS
    wanted = {"country": "country", "city": "city"}.get(label)
    if wanted and place.precision == wanted:
        score += KIND_BONUS
    return score


class Geocoder:
    def __init__(self, gazetteer: Gazetteer) -> None:
        self.gazetteer = gazetteer

    def resolve(
        self, name: str, context_countries: list[str], label: str = "location"
    ) -> GeoPoint | None:
        candidates = self.gazetteer.lookup(name)
        if candidates:
            best = max(candidates, key=lambda p: _score(p, context_countries, label))
            return GeoPoint(
                best.name, best.lat, best.lon, best.country_code, best.precision, best.geonameid
            )
        iso2 = country_from_name(name)  # gazetteer not loaded: v0.1 country table
        point = centroid(iso2) if iso2 else None
        if iso2 and point:
            return GeoPoint(name, point[0], point[1], iso2, "country")
        return None


def country_point(iso2: str) -> GeoPoint | None:
    point = centroid(iso2)
    return GeoPoint(iso2, point[0], point[1], iso2, "country") if point else None


def best_location(points: list[GeoPoint]) -> GeoPoint | None:
    """Most precise location; ties broken by first mention."""
    return max(points, key=lambda p: PRECISION_RANK[p.precision], default=None)
