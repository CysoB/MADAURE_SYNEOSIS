"""NASA FIRMS active fires. Without FIRMS_MAP_KEY the public 24 h file of one region is
used; with it, the area API. Pixels are grouped in one-degree cells: a detection is a hot
spot seen by a satellite, not a confirmed fire."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime
from math import floor

from synoesis.ingest.connectors.base import Connector
from synoesis.ingest.core.models import RawItem
from synoesis.ingest.core.sheet import secret_value

HOST = "https://firms.modaps.eosdis.nasa.gov"
PUBLIC = HOST + "/data/active_fire/modis-c6.1/csv/MODIS_C6_1_{region}_24h.csv"
CONFIDENT = 80


class FIRMSConnector(Connector):
    kind = "firms"
    channel = "bulk"

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        key = secret_value(self.cfg, self.ctx.settings)
        if key:
            area = self.cfg.params.get("area", "-18,10,40,38")
            url = f"{HOST}/api/area/csv/{key}/MODIS_NRT/{area}/1"
        else:
            url = PUBLIC.format(region=self.cfg.params.get("region", "Northern_and_Central_Africa"))
        response = self.ctx.get(url)
        if response.status_code >= 400:
            # raise_for_status would write the URL, hence the key, in logs and in the database.
            raise RuntimeError(f"FIRMS answered HTTP {response.status_code}")
        raw_ref, sha = self.ctx.store_raw(self.cfg.id, response.content, "text/csv", ".csv")
        cells: dict[tuple[int, int, str], list[dict[str, str]]] = defaultdict(list)
        for row in csv.DictReader(io.StringIO(response.text)):
            if float(row.get("confidence") or 0) < CONFIDENT:
                continue
            cell = floor(float(row["latitude"])), floor(float(row["longitude"])), row["acq_date"]
            cells[cell].append(row)
        minimum = int(self.cfg.params.get("min_detections", 10))
        busiest = sorted(cells.items(), key=lambda kv: -len(kv[1]))
        for (lat, lon, day), rows in busiest[: self.cfg.max_items]:
            if len(rows) < minimum:
                break
            power = sum(float(r.get("frp") or 0) for r in rows)
            center_lat = sum(float(r["latitude"]) for r in rows) / len(rows)
            center_lon = sum(float(r["longitude"]) for r in rows) / len(rows)
            last = max(f"{r['acq_date']} {r['acq_time'].zfill(4)}" for r in rows)
            seen = datetime.strptime(last, "%Y-%m-%d %H%M").replace(tzinfo=UTC)
            yield self.item(
                url=f"{HOST}/map/?cell={lat}_{lon}&day={day}",
                title=f"Active fires: {len(rows)} detections near {center_lat:.1f}, "
                f"{center_lon:.1f}",
                summary=(
                    f"{len(rows)} high-confidence MODIS hot spots on {day} in the one-degree cell "
                    f"{lat}, {lon} (total radiative power {power:.0f} MW). Satellite detection, "
                    "cause unknown."
                ),
                published_at=seen,
                event_time=seen,
                raw_ref=raw_ref,
                sha256=sha,
                metadata={
                    "lat": round(center_lat, 3),
                    "lon": round(center_lon, 3),
                    "detections": len(rows),
                    "frp_mw": round(power, 1),
                    "attribution": "NASA FIRMS",
                },
            )
