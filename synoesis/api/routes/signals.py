"""Signal series, anomalies and a light GeoJSON map layer."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query
from geoalchemy2.shape import to_shape
from pydantic import BaseModel
from sqlalchemy import select

from synoesis.core.db import session_scope
from synoesis.core.geo import centroid
from synoesis.core.models import Signal, SignalAnomaly, Source
from synoesis.signals.flights import MAX_PER_ZONE, describe_flight
from synoesis.signals.importance import importance_for

router = APIRouter(tags=["signals"])


class SignalOut(BaseModel):
    id: int
    source: str
    signal_type: str
    zone: str
    ts: datetime
    value: float
    raw: bool
    attributes: dict[str, Any]


class AnomalyOut(BaseModel):
    id: uuid.UUID
    source: str
    signal_type: str
    zone: str
    ts: datetime
    value: float
    baseline: float | None
    score: float
    description: str
    epistemic_status: str
    event_id: uuid.UUID | None


class ConnectorOut(BaseModel):
    id: str
    name: str
    status: str
    connector_status: str
    last_success_at: datetime | None
    last_error: str | None


@router.get("/signals")
def list_signals(
    source: str | None = None,
    zone: str | None = None,
    signal_type: str | None = None,
    raw: bool | None = None,
    limit: int = Query(200, ge=1, le=2000),
) -> list[SignalOut]:
    query = select(Signal).order_by(Signal.ts.desc())
    if source:
        query = query.where(Signal.source == source)
    if zone:
        query = query.where(Signal.zone == zone)
    if signal_type:
        query = query.where(Signal.signal_type == signal_type)
    if raw is not None:
        query = query.where(Signal.raw.is_(raw))
    with session_scope(readonly=True) as session:
        return [
            SignalOut.model_validate(r, from_attributes=True)
            for r in session.scalars(query.limit(limit))
        ]


@router.get("/signals/anomalies")
def list_anomalies(limit: int = Query(50, ge=1, le=200)) -> list[AnomalyOut]:
    with session_scope(readonly=True) as session:
        rows = session.scalars(select(SignalAnomaly).order_by(SignalAnomaly.ts.desc()).limit(limit))
        return [AnomalyOut.model_validate(r, from_attributes=True) for r in rows]


@router.get("/signals/connectors")
def list_connectors() -> list[ConnectorOut]:
    with session_scope(readonly=True) as session:
        rows = session.scalars(select(Source).where(Source.id.like("signal-%"))).all()
        return [
            ConnectorOut(
                id=r.id,
                name=r.name,
                status=r.status,
                connector_status=str((r.fetch_state or {}).get("connector_status", r.status)),
                last_success_at=r.last_success_at,
                last_error=r.last_error,
            )
            for r in rows
        ]


@router.get("/map/signals")
def map_signals(
    zoom: float = Query(2.0, ge=0, le=22), hours: int = Query(6, ge=1, le=48)
) -> dict[str, Any]:
    """Last position and trail of each craft over the last `hours`."""
    features: list[dict[str, Any]] = []
    with session_scope(readonly=True) as session:
        cutoff = datetime.now(UTC) - timedelta(hours=hours)
        raw = session.scalars(
            select(Signal)
            .where(Signal.raw.is_(True), Signal.ts >= cutoff, Signal.geom.is_not(None))
            .order_by(Signal.ts.desc())
            .limit(20_000)
        ).all()[::-1]
        grouped: dict[tuple[str, str], list[Signal]] = defaultdict(list)
        latest_by_source: dict[str, datetime] = {}
        for row in raw:
            ident = _craft_id(row)
            if ident is None:
                continue
            grouped[(row.source, ident)].append(row)
            latest_by_source[row.source] = row.ts
        tracks: list[dict[str, Any]] = []
        shown_in_zone: dict[str, int] = defaultdict(int)
        ordered = sorted(grouped.items(), key=lambda item: _aircraft_rank(item[1]))
        for (source, ident), rows in ordered:
            latest = latest_by_source.get(source)
            if latest is None or latest - rows[-1].ts > timedelta(minutes=10):
                continue
            if source == "opensky" and shown_in_zone[rows[-1].zone] >= MAX_PER_ZONE:
                continue
            if source == "opensky":
                shown_in_zone[rows[-1].zone] += 1
            attrs = _merged_attributes(rows)
            if source == "opensky" and not attrs.get("summary"):
                heading = attrs.get("heading")
                altitude = attrs.get("altitude")
                attrs.update(
                    describe_flight(
                        str(attrs.get("callsign") or ""),
                        float(heading) if heading not in (None, "") else None,
                        str(attrs.get("origin_country") or ""),
                        float(altitude) if altitude not in (None, "") else None,
                        str(attrs.get("squawk") or "") or None,
                    )
                )
            level, reason = importance_for(source, attrs)
            label = _craft_label(source, ident, attrs)
            layer = "aircraft" if source == "opensky" else "ship"
            path, times = _track_path(rows)
            if not path:
                continue
            current = path[-1]
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": current},
                    "properties": {
                        "layer": layer,
                        "source": source,
                        "zone": rows[-1].zone,
                        "ident": ident,
                        "label": label,
                        "level": level,
                        "reason": reason,
                        "heading": attrs.get("heading") or attrs.get("cog"),
                        "flight_type": attrs.get("flight_type"),
                        "summary": attrs.get("summary"),
                        "ship_type": attrs.get("ship_type"),
                        "icao24": attrs.get("icao24"),
                        "mmsi": attrs.get("mmsi"),
                        "ts": rows[-1].ts.isoformat(),
                    },
                }
            )
            if len(path) >= 2:
                tracks.append(
                    {
                        "id": ident,
                        "layer": layer,
                        "path": path,
                        "times": times,
                        "level": level,
                        "reason": reason,
                        "label": label,
                        "flight_type": attrs.get("flight_type") or "",
                        "summary": attrs.get("summary") or "",
                    }
                )
        latest: dict[tuple[str, str], Signal] = {}
        aggregates = session.scalars(
            select(Signal).where(Signal.raw.is_(False)).order_by(Signal.ts.desc()).limit(400)
        ).all()
        for row in aggregates:
            latest.setdefault((row.source, row.zone), row)
        for row in latest.values():
            if row.source == "ioda" and len(row.zone) == 2:
                point = centroid(row.zone)
                if not point:
                    continue
                lat, lon = point
                features.append(
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [lon, lat]},
                        "properties": {
                            "layer": "ioda",
                            "source": "ioda",
                            "zone": row.zone,
                            "value": row.value,
                            "signal_type": row.signal_type,
                            "ts": row.ts.isoformat(),
                        },
                    }
                )
            elif row.source == "portwatch":
                features.append(
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": _choke_point(row.zone)},
                        "properties": {
                            "layer": "chokepoint",
                            "source": "portwatch",
                            "zone": row.zone,
                            "value": row.value,
                            "ts": row.ts.isoformat(),
                            "zoom": zoom,
                        },
                    }
                )
    return {
        "type": "FeatureCollection",
        "features": features,
        "tracks": tracks,
        "total": len(features),
    }


def _aircraft_rank(rows: list[Signal]) -> tuple[int, int, float]:
    attrs = _merged_attributes(rows)
    level, _ = importance_for(rows[-1].source, attrs)
    level_rank = {"critical": 0, "attention": 1, "routine": 2}.get(level, 2)
    commercial = 0 if attrs.get("flight_type") == "commercial" else 1
    altitude = float(attrs.get("altitude") or 0)
    return (level_rank, commercial, -altitude)


def _craft_id(row: Signal) -> str | None:
    attrs = row.attributes or {}
    ident = attrs.get("icao24") or attrs.get("mmsi")
    return str(ident) if ident else None


def _merged_attributes(rows: list[Signal]) -> dict[str, Any]:
    """Keep the newest non-empty value, but honor a callsign the latest passage did record."""
    merged: dict[str, Any] = {}
    for row in rows:
        for key, value in (row.attributes or {}).items():
            if value not in (None, "") or key not in merged:
                merged[key] = value
    latest = rows[-1].attributes or {}
    for key in (
        "callsign",
        "squawk",
        "spi",
        "ship_type",
        "name",
        "flight_type",
        "summary",
        "origin_country",
    ):
        if key in latest:
            merged[key] = latest.get(key)
    return merged


def _craft_label(source: str, ident: str, attrs: dict[str, Any]) -> str:
    if source == "opensky":
        callsign = str(attrs.get("callsign") or "").strip()
        return callsign or ident
    name = str(attrs.get("name") or "").strip()
    return name or ident


def _track_path(rows: list[Signal]) -> tuple[list[list[float]], list[int]]:
    """Observed positions and their times (Unix seconds), without the immobile ones."""
    path: list[list[float]] = []
    times: list[int] = []
    for row in rows:
        if row.geom is None:
            continue
        point = to_shape(row.geom)
        coord = [round(float(point.x), 4), round(float(point.y), 4)]
        if path and abs(path[-1][0] - coord[0]) < 0.015 and abs(path[-1][1] - coord[1]) < 0.015:
            path[-1], times[-1] = coord, int(row.ts.timestamp())
            continue
        path.append(coord)
        times.append(int(row.ts.timestamp()))
    return path[-48:], times[-48:]


def _choke_point(name: str) -> list[float]:
    lowered = name.lower()
    if "suez" in lowered:
        return [32.35, 30.45]
    if "gibraltar" in lowered:
        return [-5.6, 35.97]
    if "hormuz" in lowered or "ormuz" in lowered:
        return [56.4, 26.6]
    if "mandeb" in lowered or "bab" in lowered:
        return [43.3, 12.6]
    return [20.0, 20.0]
