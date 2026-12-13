"""IODA public country signals (BGP, active probing, telescope)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from synoesis.core.config import Settings

DATASOURCES = ("bgp", "ping-slash24", "merit-nt")


def parse_series(payload: dict[str, Any]) -> list[tuple[datetime, float]]:
    points: list[tuple[datetime, float]] = []
    data = payload.get("data") or []
    groups = data[0] if data and isinstance(data[0], list) else data
    for series in groups:
        if not isinstance(series, dict):
            continue
        start = int(series.get("from") or 0)
        step = int(series.get("step") or 0) or 1
        for index, value in enumerate(series.get("values") or []):
            if value is None:
                continue
            points.append((datetime.fromtimestamp(start + index * step, tz=UTC), float(value)))
    return points


def fetch_country(
    settings: Settings, client: httpx.Client, country: str, datasource: str, hours: int = 6
) -> list[tuple[datetime, float]]:
    until = int(datetime.now(UTC).timestamp()) - 1800
    start = until - hours * 3600
    response = client.get(
        f"{settings.ioda_api_url.rstrip('/')}/signals/raw/country/{country}",
        params={"datasource": datasource, "from": start, "until": until, "maxPoints": 200},
    )
    response.raise_for_status()
    return parse_series(response.json())
