"""World panel: UCDP events and deaths per country and month since 1989 (CC BY 4.0).

The watched countries alone are too few to train a model; the aggregates of all countries are
kept in one small table. The recent months come from the monthly candidate releases, which
UCDP may revise."""

from __future__ import annotations

import csv
import io
import logging
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import IO

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from synoesis.core.geo import centroid, country_from_name
from synoesis.core.storage import ObjectStore
from synoesis.forecast.data import CANDIDATE_CSV, GED_ZIPS, _recent_releases

log = logging.getLogger(__name__)
PANEL_KEY = "reference/ucdp/panel_{release}.parquet"
FIRST_YEAR = 1989
COLUMNS = ("country", "month", "deaths", "events", "other_deaths")
_RENAMED = {
    "DR Congo (Zaire)": "CD",
    "Myanmar (Burma)": "MM",
    "Kingdom of eSwatini (Swaziland)": "SZ",
    "Bosnia-Herzegovina": "BA",
    "Macedonia, FYR": "MK",
    "North Macedonia": "MK",
    "Ivory Coast": "CI",
    "Congo": "CG",
    "Turkey": "TR",
    "Russia (Soviet Union)": "RU",
    "United States of America": "US",
    "Serbia (Yugoslavia)": "RS",
    "Yemen (North Yemen)": "YE",
    "Cambodia (Kampuchea)": "KH",
    "Madagascar (Malagasy)": "MG",
    "Zimbabwe (Rhodesia)": "ZW",
}


def month_index(day: date) -> int:
    return (day.year - FIRST_YEAR) * 12 + day.month - 1


def month_date(index: int) -> date:
    return date(FIRST_YEAR + index // 12, index % 12 + 1, 1)


def _iso2(name: str) -> str | None:
    name = name.strip()
    return _RENAMED.get(name) or country_from_name(re.sub(r"\s*\(.*\)", "", name))


class _Totals:
    def __init__(self) -> None:
        self.cells: dict[tuple[str, int], list[int]] = defaultdict(lambda: [0, 0, 0])
        self.known: set[str] = set()
        self.unknown: set[str] = set()

    def read(self, stream: IO[str], after: int = -1) -> int:
        """Add the events of months later than `after`; returns the last month read."""
        last = -1
        for row in csv.DictReader(stream):
            start = (row.get("date_start") or "")[:10]
            if not start.startswith(("19", "20")) or row["id"] in self.known:
                continue
            month = month_index(date.fromisoformat(start))
            if month <= after or month < 0:
                continue
            iso2 = _iso2(row.get("country") or "")
            if iso2 is None:
                self.unknown.add(row.get("country") or "")
                continue
            self.known.add(row["id"])
            last = max(last, month)
            deaths = int(float(row.get("best") or 0))
            cell = self.cells[(iso2, month)]
            cell[1] += 1
            cell[0 if int(row["type_of_violence"]) == 1 else 2] += deaths
        return last


def refresh_panel(store: ObjectStore, user_agent: str, today: date | None = None) -> str:
    """Rebuild the panel from the yearly release and the candidate files published since."""
    today = today or datetime.now(UTC).date()
    totals = _Totals()
    with httpx.Client(
        timeout=180, follow_redirects=True, headers={"User-Agent": user_agent}
    ) as client:
        for url in GED_ZIPS:
            try:
                content = client.get(url).raise_for_status().content
                with zipfile.ZipFile(io.BytesIO(content)) as archive:
                    name = next(n for n in archive.namelist() if n.lower().endswith(".csv"))
                    with archive.open(name) as raw:
                        covered = totals.read(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
                break
            except (httpx.HTTPError, zipfile.BadZipFile, StopIteration) as exc:
                log.warning("UCDP archive unavailable (%s): %s", type(exc).__name__, url)
        else:
            raise RuntimeError("no reachable UCDP GED archive")
        release = ""
        for year, month in _recent_releases(today, 24):
            if month_index(date(2000 + year, month, 1)) <= covered:
                break
            response = client.get(CANDIDATE_CSV.format(year=year, month=month))
            if response.status_code == 404:
                continue
            response.raise_for_status()
            release = release or f"{year}_0_{month}"
            totals.read(io.StringIO(response.content.decode("utf-8-sig")), after=covered)
    if totals.unknown:
        log.warning("countries without a code: %s", ", ".join(sorted(totals.unknown)))
    rows = sorted((c, m, *v) for (c, m), v in totals.cells.items())
    table = pa.table(dict(zip(COLUMNS, map(list, zip(*rows, strict=True)), strict=True)))
    buffer = io.BytesIO()
    pq.write_table(table, buffer, compression="zstd")
    key = PANEL_KEY.format(release=release or "yearly")
    store.put(key, buffer.getvalue(), "application/vnd.apache.parquet")
    return key


def panel_key(store: ObjectStore, today: date | None = None) -> str | None:
    for year, month in _recent_releases(today or datetime.now(UTC).date()):
        key = PANEL_KEY.format(release=f"{year}_0_{month}")
        if store.exists(key):
            return key
    return None


def newer_release(user_agent: str, key: str, today: date | None = None) -> bool:
    """Has UCDP published a month that `key` does not hold? One HEAD request a release."""
    with httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": user_agent}) as c:
        for year, month in _recent_releases(today or datetime.now(UTC).date()):
            if key == PANEL_KEY.format(release=f"{year}_0_{month}"):
                return False
            try:
                if c.head(CANDIDATE_CSV.format(year=year, month=month)).status_code == 200:
                    return True
            except httpx.HTTPError:
                return False
    return False


@dataclass(frozen=True)
class Panel:
    countries: tuple[str, ...]
    deaths: np.ndarray  # [country, month]: deaths of conflicts that involve a state
    events: np.ndarray
    other: np.ndarray  # deaths of the other kinds of violence
    neighbours: np.ndarray  # [country, 5]: nearest countries
    version: str

    @property
    def last(self) -> int:
        return int(self.deaths.shape[1]) - 1

    def row(self, country: str) -> int:
        return self.countries.index(country)


def load_panel(store: ObjectStore, key: str) -> Panel:
    table = pq.read_table(io.BytesIO(store.get(key))).to_pydict()
    return build_panel(list(zip(*(table[c] for c in COLUMNS), strict=True)), key.split("/")[-1])


def build_panel(rows: list[tuple[str, int, int, int, int]], version: str) -> Panel:
    countries = tuple(sorted({r[0] for r in rows if centroid(r[0])}))
    position = {c: i for i, c in enumerate(countries)}
    months = max(r[1] for r in rows) + 1
    deaths, events, other = (np.zeros((len(countries), months)) for _ in range(3))
    for country, month, dead, count, rest in rows:
        if country in position:
            i = position[country]
            deaths[i, month], events[i, month], other[i, month] = dead, count, rest
    points = np.radians(np.array([centroid(c) for c in countries], dtype=float))
    lat, lon = points[:, :1], points[:, 1:]
    chord = (
        np.sin((lat - lat.T) / 2) ** 2
        + np.cos(lat) * np.cos(lat.T) * np.sin((lon - lon.T) / 2) ** 2
    )
    np.fill_diagonal(chord, np.inf)
    return Panel(countries, deaths, events, other, np.argsort(chord, axis=1)[:, :5], version)
