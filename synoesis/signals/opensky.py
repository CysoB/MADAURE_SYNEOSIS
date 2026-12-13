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


@dataclass
class OpenSkyResult:
    aircraft: list[Aircraft] = field(default_factory=list)
    retry_after: float | None = None
    status: str = "active"


def parse_states(payload: dict[str, Any]) -> list[Aircraft]:
    out: list[Aircraft] = []
    for row in payload.get("states") or []:
        if not row or row[5] is None or row[6] is None:
            continue
        out.append(
            Aircraft(
                icao24=str(row[0]),
                callsign=str(row[1] or "").strip(),
                lon=float(row[5]),
                lat=float(row[6]),
                heading=float(row[10]) if row[10] is not None else None,
                on_ground=bool(row[8]),
            )
        )
    return out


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
