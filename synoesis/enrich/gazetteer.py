"""Offline GeoNames gazetteer: `cities15000`, `admin1CodesASCII` and `countryInfo` are parsed
into one place table (cities, plus synthetic rows for admin1 areas and countries) and a
name index (names and alternate names, normalized). No key, no network at query time.
"""

from __future__ import annotations

import io
import logging
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from synoesis.core.geo import ALIASES, CENTROIDS
from synoesis.core.models import GeoAdmin1, GeoCountry, GeoName, GeoPlace
from synoesis.enrich.text import norm_name

log = logging.getLogger(__name__)
DUMP_URL = "https://download.geonames.org/export/dump/"
FILES = ("cities15000.zip", "admin1CodesASCII.txt", "countryInfo.txt")
ADMIN1, COUNTRY = "ADM1", "PCLI"


@dataclass(frozen=True)
class PlaceRow:
    geonameid: int
    name: str
    country_code: str
    admin1_code: str | None
    feature_code: str
    population: int
    lat: float
    lon: float

    @property
    def precision(self) -> str:
        if self.feature_code == COUNTRY:
            return "country"
        return "admin1" if self.feature_code == ADMIN1 else "city"


@dataclass
class GazetteerData:
    places: dict[int, PlaceRow] = field(default_factory=dict)
    names: set[tuple[str, int, str]] = field(default_factory=set)  # (norm, geonameid, kind)
    admin1: list[tuple[str, str, int | None]] = field(default_factory=list)
    countries: list[tuple[str, str, str, str | None, int, int | None]] = field(default_factory=list)


def _good_name(name: str) -> bool:
    return 2 <= len(name) <= 80 and any(c.isalpha() for c in name)


def parse_dump(
    cities: Iterable[str], admin1: Iterable[str], countries: Iterable[str]
) -> GazetteerData:
    data = GazetteerData()
    by_admin1: dict[str, PlaceRow] = {}
    for line in cities:
        cols = line.rstrip("\n").split("\t")
        if len(cols) < 15:
            continue
        place = PlaceRow(
            geonameid=int(cols[0]),
            name=cols[1],
            country_code=cols[8],
            admin1_code=cols[10] or None,
            feature_code=cols[7],
            population=int(cols[14] or 0),
            lat=float(cols[4]),
            lon=float(cols[5]),
        )
        data.places[place.geonameid] = place
        for name in {cols[1], cols[2], *cols[3].split(",")}:
            if _good_name(name):
                data.names.add((norm_name(name), place.geonameid, "city"))
        key = f"{place.country_code}.{place.admin1_code}"
        if place.admin1_code and place.population > getattr(by_admin1.get(key), "population", -1):
            by_admin1[key] = place
    for line in admin1:
        cols = line.rstrip("\n").split("\t")
        if len(cols) < 4:
            continue
        code, name, ascii_name, gid = cols[0], cols[1], cols[2], int(cols[3] or 0) or None
        data.admin1.append((code, name, gid))
        anchor = by_admin1.get(code)
        if gid and anchor:  # admin1 area located at its most populous city
            cc, a1 = code.split(".", 1)
            data.places[gid] = PlaceRow(gid, name, cc, a1, ADMIN1, 0, anchor.lat, anchor.lon)
            for n in {name, ascii_name}:
                if _good_name(n):
                    data.names.add((norm_name(n), gid, "admin1"))
    capitals = {(p.country_code, norm_name(p.name)): p for p in data.places.values()}
    for line in countries:
        if line.startswith("#") or not line.strip():
            continue
        cols = line.rstrip("\n").split("\t")
        if len(cols) < 17:
            continue
        iso2, iso3, name, capital = cols[0], cols[1], cols[4], cols[5] or None
        population, gid = int(cols[7] or 0), int(cols[16] or 0) or None
        data.countries.append((iso2, iso3, name, capital, population, gid))
        point = CENTROIDS.get(iso2)
        cap = capitals.get((iso2, norm_name(capital))) if capital else None
        lat, lon = point if point else (cap.lat, cap.lon) if cap else (None, None)
        if gid and lat is not None and lon is not None:
            data.places[gid] = PlaceRow(gid, name, iso2, None, COUNTRY, population, lat, lon)
            data.names.add((norm_name(name), gid, "country"))
            for alias, code in ALIASES.items():  # multilingual names from the v0.1 table
                if code == iso2:
                    data.names.add((norm_name(alias), gid, "country"))
    return data


class Gazetteer(Protocol):
    def lookup(self, name: str) -> list[PlaceRow]: ...


class MemoryGazetteer:
    def __init__(self, data: GazetteerData) -> None:
        self.places = data.places
        self.index: dict[str, list[int]] = {}
        for norm, gid, _ in data.names:
            self.index.setdefault(norm, []).append(gid)

    def lookup(self, name: str) -> list[PlaceRow]:
        return [self.places[g] for g in self.index.get(norm_name(name), []) if g in self.places]


class PostgresGazetteer:
    def __init__(self, session: Session) -> None:
        self.session = session
        self._cache: dict[str, list[PlaceRow]] = {}

    def lookup(self, name: str) -> list[PlaceRow]:
        key = norm_name(name)
        if key not in self._cache:
            rows = self.session.scalars(
                select(GeoPlace)
                .join(GeoName, GeoName.geonameid == GeoPlace.geonameid)
                .where(GeoName.name_norm == key)
            )
            self._cache[key] = [
                PlaceRow(
                    r.geonameid,
                    r.name,
                    r.country_code,
                    r.admin1_code,
                    r.feature_code or "",
                    r.population,
                    r.lat,
                    r.lon,
                )
                for r in rows
            ]
        return self._cache[key]


def download(directory: Path, transport: httpx.BaseTransport | None = None) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=120.0, transport=transport, follow_redirects=True) as http:
        for name in FILES:
            target = directory / name
            if target.exists():
                continue
            log.info("downloading %s", name)
            response = http.get(DUMP_URL + name)
            response.raise_for_status()
            target.write_bytes(response.content)


def read_dump(directory: Path) -> GazetteerData:
    with zipfile.ZipFile(directory / "cities15000.zip") as archive:
        cities = io.TextIOWrapper(archive.open("cities15000.txt"), encoding="utf-8")
        admin1 = (directory / "admin1CodesASCII.txt").read_text(encoding="utf-8").splitlines()
        countries = (directory / "countryInfo.txt").read_text(encoding="utf-8").splitlines()
        return parse_dump(cities, admin1, countries)


def _copy_rows(
    session: Session, table: str, columns: str, rows: Iterator[tuple[object, ...]]
) -> int:
    count = 0
    raw = session.connection().connection.driver_connection
    if raw is None:
        raise RuntimeError("no DBAPI connection for COPY")
    with raw.cursor() as cur, cur.copy(f"COPY {table} ({columns}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)
            count += 1
    return count


def _unique_names(data: GazetteerData) -> Iterator[tuple[object, ...]]:
    seen: set[tuple[str, int]] = set()
    for norm, gid, kind in sorted(data.names):
        if norm and gid in data.places and (norm, gid) not in seen:
            seen.add((norm, gid))
            yield norm, gid, kind


def load_into_db(session: Session, data: GazetteerData) -> dict[str, int]:
    """Replace the gazetteer tables with `data` (bulk COPY)."""
    for model in (GeoName, GeoPlace, GeoAdmin1, GeoCountry):
        session.execute(delete(model))
    places = _copy_rows(
        session,
        "geonames_places",
        "geonameid, name, country_code, admin1_code, feature_code, population, lat, lon",
        (
            (
                p.geonameid,
                p.name,
                p.country_code,
                p.admin1_code,
                p.feature_code,
                p.population,
                p.lat,
                p.lon,
            )
            for p in data.places.values()
        ),
    )
    names = _copy_rows(
        session,
        "geonames_names",
        "name_norm, geonameid, kind",
        _unique_names(data),
    )
    _copy_rows(session, "geonames_admin1", "code, name, geonameid", iter(data.admin1))
    _copy_rows(
        session,
        "geonames_countries",
        "iso2, iso3, name, capital, population, geonameid",
        iter(data.countries),
    )
    return {
        "places": places,
        "names": names,
        "admin1": len(data.admin1),
        "countries": len(data.countries),
    }
