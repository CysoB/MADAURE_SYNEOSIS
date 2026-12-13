"""Historical counts: UCDP GED (per-country CSVs republished on HDX, stored once as Parquet in
MinIO) and SYNOESIS's own events."""

from __future__ import annotations

import csv
import io
import logging
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.core.models import Document, Event
from synoesis.core.storage import ObjectStore

log = logging.getLogger(__name__)
HDX_API = "https://data.humdata.org/api/3/action/package_show"
UCDP_KEY = "reference/ucdp/ged_hdx.parquet"
# ISO2 -> (ISO3, HDX dataset slug)
UCDP_COUNTRIES: dict[str, tuple[str, str]] = {
    "ML": ("MLI", "mali"),
    "BF": ("BFA", "burkina-faso"),
    "NE": ("NER", "niger"),
    "TD": ("TCD", "chad"),
    "LY": ("LBY", "libya"),
    "DZ": ("DZA", "algeria"),
    "YE": ("YEM", "yemen"),
}
COLUMNS = ("id", "iso3", "date_start", "type_of_violence", "best", "latitude", "longitude")
# Official UCDP often times out from this machine; HDX returns 406 to bots.
# These public CC-BY 4.0 copies of the official GED archive are the fallback.
GED_ZIPS = (
    "https://ucdp.uu.se/downloads/ged/ged261-csv.zip",
    "https://z.yuiseki.net/static/ucdp/ged261-csv.zip",
    "https://github.com/DiogoRibeiro7/data/raw/main/datasets/ucdp-ged-25-1/raw/ged251-csv.zip",
)
COUNTRY_ISO3 = {
    "Mali": "MLI",
    "Burkina Faso": "BFA",
    "Niger": "NER",
    "Chad": "TCD",
    "Libya": "LBY",
    "Algeria": "DZA",
    "Yemen": "YEM",
    "Yemen (North Yemen)": "YEM",
}


@dataclass(frozen=True)
class Series:
    """Daily counts from `start` to `end` inclusive (missing days are zero)."""

    start: date
    end: date
    counts: tuple[int, ...]
    version: str

    @classmethod
    def from_dates(cls, dates: list[date], start: date, end: date, version: str) -> Series:
        by_day = Counter(d for d in dates if start <= d <= end)
        days = (end - start).days + 1
        return cls(
            start, end, tuple(by_day.get(start + timedelta(i), 0) for i in range(days)), version
        )

    def blocks(self, horizon_days: int, until: date | None = None) -> list[tuple[date, int]]:
        """Non-overlapping block sums aligned on `until` (default: the series end)."""
        last = min(until or self.end, self.end)
        out: list[tuple[date, int]] = []
        stop = (last - self.start).days + 1
        while stop - horizon_days >= 0:
            begin = stop - horizon_days
            out.append((self.start + timedelta(begin), sum(self.counts[begin:stop])))
            stop = begin
        return out[::-1]

    def month_factor(self, month: int, until: date) -> float:
        """Seasonal multiplier of a calendar month, shrunk towards 1 and clipped to [0.5, 2]."""
        n = (min(until, self.end) - self.start).days + 1
        if n < 365:
            return 1.0
        total, in_month, month_days = 0, 0, 0
        for i in range(n):
            day = self.start + timedelta(i)
            total += self.counts[i]
            if day.month == month:
                in_month += self.counts[i]
                month_days += 1
        if not total or not month_days:
            return 1.0
        raw = (in_month / month_days) / (total / n)
        return min(2.0, max(0.5, 0.5 + 0.5 * raw))


def _hdx_csv_url(client: httpx.Client, slug: str) -> str:
    response = client.get(HDX_API, params={"id": f"ucdp-data-for-{slug}"})
    response.raise_for_status()
    for resource in response.json()["result"]["resources"]:
        if resource.get("format", "").upper() == "CSV" and "conflict_data" in resource["url"]:
            return str(resource["url"])
    raise LookupError(f"no UCDP CSV for {slug}")


def _append_row(rows: dict[str, list[object]], iso3: str, row: dict[str, str]) -> None:
    if not row.get("date_start", "").startswith(("19", "20")):
        return
    rows["id"].append(int(row["id"]))
    rows["iso3"].append(iso3)
    rows["date_start"].append(row["date_start"][:10])
    rows["type_of_violence"].append(int(row["type_of_violence"]))
    rows["best"].append(int(float(row["best"] or 0)))
    rows["latitude"].append(float(row["latitude"] or 0))
    rows["longitude"].append(float(row["longitude"] or 0))


def _from_hdx(client: httpx.Client, rows: dict[str, list[object]]) -> None:
    for iso3, slug in UCDP_COUNTRIES.values():
        text = client.get(_hdx_csv_url(client, slug)).raise_for_status().text
        for row in csv.DictReader(io.StringIO(text)):
            _append_row(rows, iso3, row)
        log.info("UCDP HDX %s: %d events so far", iso3, len(rows["id"]))


def _from_ged_zip(client: httpx.Client, rows: dict[str, list[object]]) -> str:
    last_error: Exception | None = None
    wanted = set(COUNTRY_ISO3)
    for url in GED_ZIPS:
        try:
            response = client.get(url, timeout=180)
            response.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                name = next(n for n in archive.namelist() if n.lower().endswith(".csv"))
                with archive.open(name) as raw:
                    text = io.TextIOWrapper(raw, encoding="utf-8", newline="")
                    for row in csv.DictReader(text):
                        country = (row.get("country") or "").strip()
                        if country not in wanted:
                            continue
                        _append_row(rows, COUNTRY_ISO3[country], row)
            log.info("UCDP GED zip %s: %d events", url, len(rows["id"]))
            return url
        except Exception as exc:
            last_error = exc
            log.warning("UCDP zip unavailable (%s): %s", type(exc).__name__, url)
    raise RuntimeError(f"no reachable UCDP GED archive ({type(last_error).__name__})")


def download_ucdp(store: ObjectStore, user_agent: str) -> int:
    """Download UCDP GED once and store the watched countries as Parquet in MinIO."""
    if store.exists(UCDP_KEY):
        table = pq.read_table(io.BytesIO(store.get(UCDP_KEY)), columns=["id"])
        return table.num_rows
    rows: dict[str, list[object]] = {c: [] for c in COLUMNS}
    with httpx.Client(timeout=120, follow_redirects=True, headers={"User-Agent": user_agent}) as c:
        try:
            _from_hdx(c, rows)
        except Exception as exc:
            log.warning("HDX UCDP unavailable (%s); trying public GED archives", type(exc).__name__)
            rows = {c: [] for c in COLUMNS}
            _from_ged_zip(c, rows)
    if not rows["id"]:
        raise RuntimeError("UCDP download produced no events for the watched countries")
    buffer = io.BytesIO()
    pq.write_table(pa.table(rows), buffer, compression="zstd")
    store.put(UCDP_KEY, buffer.getvalue(), "application/vnd.apache.parquet")
    return len(rows["id"])


def ucdp_series(store: ObjectStore, country: str, since: date = date(2010, 1, 1)) -> Series:
    iso3 = UCDP_COUNTRIES[country][0]
    table = pq.read_table(io.BytesIO(store.get(UCDP_KEY)), columns=["iso3", "date_start"])
    all_dates = [date.fromisoformat(d) for d in table.column("date_start").to_pylist()]
    coverage_end = max(all_dates)  # same release for every country
    dates = [
        d for d, iso in zip(all_dates, table.column("iso3").to_pylist(), strict=True) if iso == iso3
    ]
    return Series.from_dates(dates, since, coverage_end, f"ucdp-ged-hdx:{coverage_end}")


def events_series(session: Session, country: str, category: str) -> Series:
    """Our own events, from the first collection day to yesterday."""
    first = session.scalar(select(func.min(Document.collected_at)))
    today = datetime.now(UTC).date()
    start = first.date() if first else today
    times = session.scalars(
        select(Event.time_from).where(
            Event.country_code == country,
            Event.category == category,
            Event.time_from.is_not(None),
        )
    ).all()
    end = today - timedelta(days=1)
    return Series.from_dates([t.date() for t in times if t], start, end, f"synoesis-events:{end}")
