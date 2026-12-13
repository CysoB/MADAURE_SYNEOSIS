"""Signal series, anomalies and a light GeoJSON map layer."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from geoalchemy2.shape import to_shape
from pydantic import BaseModel
from sqlalchemy import select

from synoesis.core.db import session_scope
from synoesis.core.geo import centroid
from synoesis.core.models import Signal, SignalAnomaly, Source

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
def map_signals(zoom: float = Query(2.0, ge=0, le=22)) -> dict[str, Any]:
    features: list[dict[str, Any]] = []
    with session_scope(readonly=True) as session:
        raw = session.scalars(
            select(Signal).where(Signal.raw.is_(True)).order_by(Signal.ts.desc()).limit(800)
        ).all()
        for row in raw:
            if row.geom is None:
                continue
            point = to_shape(row.geom)
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [point.x, point.y]},
                    "properties": {
                        "layer": "aircraft" if row.source == "opensky" else "ship",
                        "source": row.source,
                        "zone": row.zone,
                        "heading": (row.attributes or {}).get("heading")
                        or (row.attributes or {}).get("cog"),
                        "ship_type": (row.attributes or {}).get("ship_type"),
                        "ts": row.ts.isoformat(),
                    },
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
    return {"type": "FeatureCollection", "features": features, "total": len(features)}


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
