"""Geocoding of place mentions against the offline gazetteer.

Disambiguation: a country mentioned in the document outweighs everything (Constantine in
a text about Algeria is the Algerian city), then population, then the kind of place the
NER label asked for. Precision is kept: point (coordinates given by the source), city,
admin1, country.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.core.geo import centroid, country_from_name, detect_countries
from synoesis.core.models import GeoPlace
from synoesis.core.seas import sea_at
from synoesis.enrich.events import haversine_km
from synoesis.enrich.gazetteer import ADMIN1, COUNTRY, Gazetteer, PlaceRow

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


MAX_TOWN_KM = 100.0
MAX_COAST_KM = 370.0  # 200 nautical miles
# "maritime": exact coordinates at sea. The zone has a name, the event has no country.
PRECISION_RANK = {"maritime": 4, "point": 4, "city": 3, "admin1": 2, "country": 1}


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


def near(session: Session, point: GeoPoint, expected: list[str]) -> GeoPoint:
    """Name and country of raw coordinates: the nearest town under `MAX_TOWN_KM`, looked for
    first in the countries the record names (a border town may be nearer on the other side).
    Coordinates at sea keep no country."""
    reach = MAX_TOWN_KM / 111.0
    wide = reach / max(math.cos(math.radians(point.lat)), 0.2)
    towns = session.scalars(
        select(GeoPlace).where(
            GeoPlace.lat.between(point.lat - reach, point.lat + reach),
            GeoPlace.lon.between(point.lon - wide, point.lon + wide),
            GeoPlace.feature_code.not_in((COUNTRY, ADMIN1)),
        )
    ).all()
    found = [(haversine_km(point.lat, point.lon, t.lat, t.lon), t) for t in towns]
    found = [row for row in found if row[0] <= MAX_TOWN_KM]
    named = [row for row in found if row[1].country_code in expected]
    if not (named or found):
        if sea := sea_at(point.lat, point.lon):
            coast = _coast(session, point)
            name = f"{sea}, au large de {coast}" if coast else sea
            return replace(point, name=name, country_code=None, precision="maritime")
        only = expected[0] if len(expected) == 1 else None
        return replace(point, name=point.name if only is None else only, country_code=only)
    km, town = min(named or found, key=lambda row: row[0])
    name = town.name if km < 5 else f"à {km:.0f} km de {town.name}"
    return replace(point, name=name, country_code=town.country_code)


def _coast(session: Session, point: GeoPoint) -> str | None:
    """Country of the nearest town within `MAX_COAST_KM`: a landmark, never the event's country."""
    reach = MAX_COAST_KM / 111.0
    wide = reach / max(math.cos(math.radians(point.lat)), 0.2)
    towns = session.scalars(
        select(GeoPlace).where(
            GeoPlace.lat.between(point.lat - reach, point.lat + reach),
            GeoPlace.lon.between(point.lon - wide, point.lon + wide),
            GeoPlace.feature_code.not_in((COUNTRY, ADMIN1)),
        )
    ).all()
    found = [(haversine_km(point.lat, point.lon, t.lat, t.lon), t.country_code) for t in towns]
    km, code = min((r for r in found if r[1]), default=(math.inf, None))
    if code is None or km > MAX_COAST_KM:
        return None
    place = country_point(code)
    return place.name if place else None


def country_named(text: str) -> GeoPoint | None:
    """Country of a statement without a place, when it names one country and no other."""
    found = detect_countries(text)
    return country_point(found[0]) if len(found) == 1 else None


def claim_place(text: str, document_place: GeoPoint | None) -> GeoPoint | None:
    """Place of a claim that gives none. The place of its document holds, unless the claim
    names another country; coordinates given by the source always hold."""
    named = country_named(text)
    if named is None or document_place is None:
        return named or document_place
    exact = document_place.precision in ("point", "maritime")
    return document_place if exact or document_place.country_code == named.country_code else named


def best_location(points: list[GeoPoint]) -> GeoPoint | None:
    """Most precise location; ties broken by first mention."""
    return max(points, key=lambda p: PRECISION_RANK[p.precision], default=None)
