"""OpenSky states, OAuth2 client-credentials, watchlist bboxes only."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from synoesis.core.config import Settings


@dataclass
class TokenCache:
    access_token: str = ""
    expires_at: float = 0.0

    def valid(self, now: float | None = None) -> bool:
        return bool(self.access_token) and (now or time.time()) < self.expires_at - 60


@dataclass
class Aircraft:
    icao24: str
    callsign: str
    lon: float
    lat: float
    heading: float | None
    on_ground: bool
    altitude: float | None = None
    velocity: float | None = None
    vertical_rate: float | None = None
    squawk: str | None = None
    spi: bool = False
    origin_country: str = ""


@dataclass
class OpenSkyResult:
    aircraft: list[Aircraft] = field(default_factory=list)
    retry_after: float | None = None
    status: str = "active"


def _cell(row: list[Any], index: int) -> Any:
    return row[index] if len(row) > index else None


def parse_states(payload: dict[str, Any]) -> list[Aircraft]:
    out: list[Aircraft] = []
    for row in payload.get("states") or []:
        if not row or _cell(row, 5) is None or _cell(row, 6) is None:
            continue
        heading = _cell(row, 10)
        altitude = _cell(row, 7)
        velocity = _cell(row, 9)
        vertical = _cell(row, 11)
        squawk = _cell(row, 14)
        out.append(
            Aircraft(
                icao24=str(row[0]),
                callsign=str(row[1] or "").strip(),
                lon=float(row[5]),
                lat=float(row[6]),
                heading=float(heading) if heading is not None else None,
                on_ground=bool(_cell(row, 8)),
                altitude=float(altitude) if altitude is not None else None,
                velocity=float(velocity) if velocity is not None else None,
                vertical_rate=float(vertical) if vertical is not None else None,
                squawk=str(squawk).strip() if squawk else None,
                spi=bool(_cell(row, 15)),
                origin_country=str(_cell(row, 2) or ""),
            )
        )
    return out


def credit_cost(params: dict[str, Any]) -> int:
    """Credits of one /states/all call, by bounding-box area in square degrees."""
    try:
        area = abs(float(params["lamax"]) - float(params["lamin"])) * abs(
            float(params["lomax"]) - float(params["lomin"])
        )
    except (KeyError, ValueError):
        return 4
    return 1 if area <= 25 else 2 if area <= 100 else 3 if area <= 400 else 4


def fetch_token(settings: Settings, client: httpx.Client, cache: TokenCache) -> str:
    if cache.valid():
        return cache.access_token
    response = client.post(
        settings.opensky_token_url,
        data={
            "grant_type": "client_credentials",
            "client_id": settings.opensky_client_id,
            "client_secret": settings.opensky_client_secret.get_secret_value(),
        },
    )
    response.raise_for_status()
    payload = response.json()
    cache.access_token = str(payload["access_token"])
    cache.expires_at = time.time() + float(payload.get("expires_in", 1800))
    return cache.access_token


def fetch_bbox(
    settings: Settings,
    client: httpx.Client,
    cache: TokenCache,
    bbox: list[float],
) -> OpenSkyResult:
    west, south, east, north = bbox
    token = fetch_token(settings, client, cache)
    response = client.get(
        f"{settings.opensky_api_url.rstrip('/')}/states/all",
        params={"lamin": south, "lomin": west, "lamax": north, "lomax": east},
        headers={"Authorization": f"Bearer {token}"},
    )
    if response.status_code == 429:
        retry = response.headers.get("Retry-After") or response.headers.get(
            "X-Rate-Limit-Retry-After-Seconds"
        )
        return OpenSkyResult(retry_after=float(retry or 60), status="degraded")
    response.raise_for_status()
    return OpenSkyResult(aircraft=parse_states(response.json()))
