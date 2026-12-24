"""UCDP Candidate Events: conflict events coded by Uppsala University, monthly, CC BY 4.0.

Without UCDP_ACCESS_TOKEN the public monthly CSV is used (bulk file); with it, the API
(header `x-ucdp-access-token`, 5 000 requests a day)."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from synoesis.core.geo import country_from_name
from synoesis.ingest.connectors.base import Connector
from synoesis.ingest.core.models import RawItem
from synoesis.ingest.core.sheet import secret_value
from synoesis.processing.normalize import parse_datetime

FILES = "https://ucdp.uu.se/downloads/candidateged/GEDEvent_v{year}_0_{month}.csv"
API = "https://ucdpapi.pcr.uu.se/api/gedevents/{year}.0.{month}"
VIOLENCE = {"1": "state-based conflict", "2": "non-state conflict", "3": "one-sided violence"}
LOOKBACK_MONTHS = 4


def recent_months(now: datetime) -> list[tuple[int, int]]:
    """(two-digit year, month) of the releases to try, latest first."""
    year, month, out = now.year, now.month, []
    for _ in range(LOOKBACK_MONTHS):
        month -= 1
        if month == 0:
            year, month = year - 1, 12
        out.append((year % 100, month))
    return out


class UCDPConnector(Connector):
    kind = "ucdp"
    channel = "bulk"

    def _rows(self) -> tuple[list[dict[str, Any]], str, str, str]:
        token = secret_value(self.cfg, self.ctx.settings)
        last = 0
        for year, month in recent_months(self.ctx.now()):
            release = f"{year}.0.{month}"
            if self.state.get("release") == release:
                return [], release, "", ""  # already read: one file a month
            if token:
                rows, raw_ref, sha, last = self._api_rows(year, month, token)
            else:
                rows, raw_ref, sha, last = self._file_rows(year, month)
            if last != 404:
                return rows, release, raw_ref, sha
        raise RuntimeError(f"no UCDP candidate release found (last answer: HTTP {last})")

    def _file_rows(self, year: int, month: int) -> tuple[list[dict[str, Any]], str, str, int]:
        response = self.ctx.get(FILES.format(year=year, month=month))
        if response.status_code == 404:
            return [], "", "", 404
        response.raise_for_status()
        raw_ref, sha = self.ctx.store_raw(self.cfg.id, response.content, "text/csv", ".csv")
        text = response.content.decode("utf-8-sig", "replace")
        return list(csv.DictReader(io.StringIO(text))), raw_ref, sha, 200

    def _api_rows(
        self, year: int, month: int, token: str
    ) -> tuple[list[dict[str, Any]], str, str, int]:
        url: str | None = API.format(year=year, month=month) + "?pagesize=1000"
        rows: list[dict[str, Any]] = []
        raw_ref = sha = ""
        while url and url.startswith("https://ucdpapi.pcr.uu.se/"):
            response = self.ctx.get(url, headers={"x-ucdp-access-token": token})
            if response.status_code == 404:
                return [], "", "", 404
            response.raise_for_status()
            raw_ref, sha = self.ctx.store_raw(
                self.cfg.id, response.content, "application/json", ".json"
            )
            page = response.json()
            rows += page.get("Result") or []
            url = page.get("NextPageUrl") or None
        return rows, raw_ref, sha, 200

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        rows, release, raw_ref, sha = self._rows()
        wanted = set(self.cfg.params.get("countries", []))
        chosen = []
        for row in rows:
            country = country_from_name(str(row.get("country") or "").split(" (")[0])
            if not wanted or country in wanted:
                chosen.append((country, row))
        chosen.sort(key=lambda pair: str(pair[1].get("date_start")), reverse=True)
        for country, row in chosen[: self.cfg.max_items]:
            when = parse_datetime(str(row.get("date_start"))[:10])
            best = row.get("best")
            place = row.get("where_coordinates") or row.get("adm_1") or row.get("country")
            violence = VIOLENCE.get(str(row.get("type_of_violence")), "organized violence")
            deaths = "unknown number of" if best in (None, "") else best
            yield self.item(
                url=f"https://ucdp.uu.se/downloads/?release={release}&event={row.get('id')}",
                title=f"{row.get('dyad_name')}: {violence} in {place}, {row.get('country')}",
                summary=(
                    f"UCDP candidate event of {str(row.get('date_start'))[:10]}: {violence} "
                    f"between {row.get('side_a')} and {row.get('side_b')} in {place}, "
                    f"{row.get('country')}. Best estimate: {deaths} death(s). Candidate data, "
                    "may be revised."
                ),
                published_at=None,
                event_time=when,
                country=country,
                raw_ref=raw_ref,
                sha256=sha,
                metadata={
                    "ucdp_id": row.get("id"),
                    "release": release,
                    "best": best,
                    "low": row.get("low"),
                    "high": row.get("high"),
                    "lat": float(row["latitude"]) if row.get("latitude") else None,
                    "lon": float(row["longitude"]) if row.get("longitude") else None,
                    "sources": str(row.get("source_office") or "")[:300],
                    "attribution": "UCDP Candidate Events Dataset, Uppsala University (CC BY 4.0)",
                },
            )
        self.state["release"] = release
