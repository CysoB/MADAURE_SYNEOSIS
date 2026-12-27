"""IMF PortWatch ArcGIS layers. Pagination is required (about 1 000 rows per call)."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from synoesis.core.config import Settings

PAGE = 1000
RETRY_AFTER_S = 61.0  # the quota of the public layer is per minute, shared by its users
WATCHED = ("suez", "gibraltar", "hormuz", "bab", "mandeb", "ormuz")


def query_url(settings: Settings, layer: str) -> str:
    return f"{settings.portwatch_url.rstrip('/')}/{layer}/FeatureServer/0/query"


def paginate(
    client: httpx.Client,
    url: str,
    where: str = "1=1",
    out_fields: str = "*",
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    offset, waited = 0, 0
    while True:
        response = client.get(
            url,
            params={
                "where": where,
                "outFields": out_fields,
                "returnGeometry": "false",
                "resultOffset": offset,
                "resultRecordCount": PAGE,
                "f": "json",
            },
        )
        response.raise_for_status()
        payload = response.json()
        if "error" in payload:
            code = (payload["error"] or {}).get("code")
            if code == 429 and waited < 3:  # ArcGIS throttles inside a 200 response
                waited += 1
                sleep(RETRY_AFTER_S + 13 * waited)  # not at the same second as the others
                continue
            raise RuntimeError(f"PortWatch query error {code}")
        features = payload.get("features") or []
        rows.extend(f.get("attributes") or {} for f in features)
        if len(features) < PAGE and not payload.get("exceededTransferLimit"):
            break
        if not features:
            break
        offset += len(features)
        if offset > 20_000:
            break
    return rows


def parse_daily(rows: list[dict[str, Any]]) -> list[tuple[str, datetime, float]]:
    out: list[tuple[str, datetime, float]] = []
    for row in rows:
        name = str(row.get("portname") or row.get("portid") or "")
        raw_date = row.get("date")
        value = row.get("n_total")
        if raw_date is None or value is None:
            continue
        if isinstance(raw_date, (int, float)):
            ts = datetime.fromtimestamp(float(raw_date) / 1000, tz=UTC)
        else:
            ts = datetime.fromisoformat(str(raw_date)[:10]).replace(tzinfo=UTC)
        out.append((name, ts, float(value)))
    return out


def fetch_chokepoints(
    settings: Settings, client: httpx.Client
) -> list[tuple[str, datetime, float]]:
    rows = paginate(
        client,
        query_url(settings, "Daily_Chokepoints_Data"),
        where="date >= CURRENT_TIMESTAMP - 40",
        out_fields="portid,portname,date,n_total",
    )
    parsed = parse_daily(rows)
    return [item for item in parsed if any(token in item[0].lower() for token in WATCHED)]
