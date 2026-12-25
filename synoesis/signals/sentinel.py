"""What Sentinel-2 measures on the ground before and after a serious, well-located event.

Copernicus Statistical API: numbers over a small square, no image downloaded. The change of an
index is an observation. It is stored as a weak signal for the analyst to sort, never as the
confirmation of an event nor of its cause. Without a key nothing is requested."""

from __future__ import annotations

import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import AuditLog, Claim, Event, WeakSignal

TOKEN_URL = (
    "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
)
STATISTICS_URL = "https://sh.dataspace.copernicus.eu/api/v1/statistics"
ACTION = "sentinel.request"
CATEGORIES = ("natural_disaster", "political_violence", "accident")
MIN_ORIGINS = 2
HALF_SIDE_KM = 1.0
BEFORE, AFTER = 30, 10  # days compared on each side
MIN_AGE = timedelta(days=AFTER)
MAX_AGE = timedelta(days=45)
NOTABLE = 0.1  # change of the burn ratio read as moderate or more in the fire literature
SEVERE = re.compile(
    r"\b(killed|dead|deaths?|destroy\w*|explosion|morts?|tués?|détrui\w*|séisme|earthquake|"
    r"wildfires?|incendies?|muertos?|toten?|погибл\w*)\b|قتل|مقتل|زلزال|死|사망",
    re.I,
)
# Normalized burn ratio: falls when vegetation or buildings burn or are razed.
EVALSCRIPT = """//VERSION=3
function setup() {
  return {input: [{bands: ["B8A", "B12", "SCL", "dataMask"]}],
          output: [{id: "nbr", bands: 1}, {id: "dataMask", bands: 1}]};
}
function evaluatePixel(s) {
  var cloud = [3, 8, 9, 10].indexOf(s.SCL) >= 0;
  var sum = s.B8A + s.B12;
  return {nbr: [sum ? (s.B8A - s.B12) / sum : 0], dataMask: [cloud || !sum ? 0 : s.dataMask]};
}"""


@dataclass(frozen=True)
class Target:
    event_id: uuid.UUID
    title: str
    country: str | None
    lat: float
    lon: float
    at: datetime


def enabled(settings: Settings) -> bool:
    return bool(
        settings.copernicus_client_id and settings.copernicus_client_secret.get_secret_value()
    )


def request_body(target: Target, start: datetime, end: datetime) -> dict[str, Any]:
    dlat = HALF_SIDE_KM / 111.0
    dlon = dlat / max(0.1, math.cos(math.radians(target.lat)))
    return {
        "input": {
            "bounds": {
                "bbox": [
                    target.lon - dlon,
                    target.lat - dlat,
                    target.lon + dlon,
                    target.lat + dlat,
                ],
                "properties": {"crs": "http://www.opengis.net/def/crs/OGC/1.3/CRS84"},
            },
            "data": [{"type": "sentinel-2-l2a", "dataFilter": {"maxCloudCoverage": 60}}],
        },
        "aggregation": {
            "timeRange": {"from": f"{start:%Y-%m-%dT00:00:00Z}", "to": f"{end:%Y-%m-%dT00:00:00Z}"},
            "aggregationInterval": {"of": "P5D"},
            "evalscript": EVALSCRIPT,
            "width": 100,
            "height": 100,
        },
    }


def parse(payload: dict[str, Any]) -> list[tuple[datetime, float]]:
    """(date, mean) of the intervals where at least a third of the square was seen."""
    out = []
    for row in payload.get("data", []):
        stats = row.get("outputs", {}).get("nbr", {}).get("bands", {}).get("B0", {}).get("stats")
        if not stats or not stats.get("sampleCount") or not isinstance(stats.get("mean"), float):
            continue  # clouds: nothing was seen, which is not a zero
        if stats.get("noDataCount", 0) > 2 * stats["sampleCount"] / 3:
            continue
        day = datetime.fromisoformat(row["interval"]["from"].replace("Z", "+00:00"))
        if math.isfinite(stats["mean"]):
            out.append((day, stats["mean"]))
    return out


def change(series: Sequence[tuple[datetime, float]], at: datetime) -> dict[str, float] | None:
    """Median before minus median after; None when one side was never seen."""
    # An interval of five days that contains the event belongs to neither side.
    before = sorted(v for d, v in series if d + timedelta(days=5) <= at)
    after = sorted(v for d, v in series if d >= at)
    if not before or not after:
        return None
    b, a = before[len(before) // 2], after[len(after) // 2]
    return {"before": round(b, 3), "after": round(a, 3), "change": round(b - a, 3)}


def used_this_month(session: Session, now: datetime) -> int:
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    query = select(func.count()).where(AuditLog.action == ACTION, AuditLog.at >= start)
    return session.scalar(query) or 0


def targets(session: Session, now: datetime, limit: int = 5) -> list[Target]:
    """Serious events located to a point, old enough for a satellite pass since."""
    done = select(WeakSignal.key).where(WeakSignal.kind == "imagery")
    asked = select(AuditLog.target).where(AuditLog.action == ACTION)
    known = {k.removeprefix("imagery:") for k in session.scalars(done)} | set(
        session.scalars(asked)
    )
    rows = session.execute(
        select(Event, func.ST_Y(Event.geom), func.ST_X(Event.geom))
        .where(
            Event.category.in_(CATEGORIES),
            Event.precision == "point",
            Event.independent_origins >= MIN_ORIGINS,
            Event.time_from.between(now - MAX_AGE, now - MIN_AGE),
        )
        .order_by(Event.independent_origins.desc(), Event.id)
    ).tuples()
    out = []
    for event, lat, lon in rows:
        if str(event.id) in known or event.time_from is None:
            continue
        texts = session.scalars(select(Claim.text).where(Claim.event_id == event.id).limit(20))
        if not SEVERE.search(" ".join([event.title, *texts])):
            continue
        out.append(Target(event.id, event.title, event.country_code, lat, lon, event.time_from))
        if len(out) == limit:
            break
    return out


def measure(settings: Settings, client: httpx.Client, target: Target) -> dict[str, float] | None:
    answer = client.post(
        TOKEN_URL,
        data={
            "grant_type": "client_credentials",
            "client_id": settings.copernicus_client_id,
            "client_secret": settings.copernicus_client_secret.get_secret_value(),
        },
    )
    if answer.status_code != 200:
        raise RuntimeError(f"Copernicus refused the credentials: HTTP {answer.status_code}")
    response = client.post(
        STATISTICS_URL,
        json=request_body(
            target, target.at - timedelta(days=BEFORE), target.at + timedelta(days=AFTER)
        ),
        headers={"Authorization": f"Bearer {answer.json()['access_token']}"},
    )
    if response.status_code != 200:
        raise RuntimeError(f"Copernicus statistics: HTTP {response.status_code}")
    return change(parse(response.json()), target.at)


def run(settings: Settings, client: httpx.Client | None = None) -> dict[str, Any]:
    if not enabled(settings):
        return {"status": "désactivé, clé absente"}
    now = datetime.now(UTC)
    with session_scope() as session:
        left = settings.sentinel_requests_per_month - used_this_month(session, now)
        chosen = targets(session, now, limit=max(0, min(5, left)))
    seen = 0
    with client or httpx.Client(timeout=60) as http:
        for target in chosen:
            with session_scope() as session:  # counted before the call: a failure costs quota too
                session.add(AuditLog(actor="system", action=ACTION, target=str(target.event_id)))
            found = measure(settings, http, target)
            if found is None or abs(found["change"]) < NOTABLE:
                continue
            seen += 1
            with session_scope() as session:
                session.execute(_signal(target, found, now))
    return {"status": "ok", "requests": len(chosen), "signals": seen, "left": left - len(chosen)}


def _signal(target: Target, found: dict[str, float], now: datetime) -> Any:
    return (
        insert(WeakSignal)
        .values(
            id=uuid.uuid4(), kind="imagery", key=f"imagery:{target.event_id}", status="new",
            title=f"Sol modifié · {target.title}"[:300],
            description=(
                f"Sur un carré de {2 * HALF_SIDE_KM:.0f} km, l'indice de brûlure mesuré par "
                f"Sentinel-2 passe de {found['before']} à {found['after']}. Une récolte, une "
                "crue ou une coupe donnent aussi ce changement : la cause n'est pas mesurée."
            ),
            country_code=target.country, score=round(10 * abs(found["change"]), 1),
            detail={**found, "attribution": "Contains modified Copernicus Sentinel data"},
            document_ids=[], event_ids=[target.event_id], first_seen=now, last_seen=now,
        )
        .on_conflict_do_nothing()
    )  # fmt: skip
