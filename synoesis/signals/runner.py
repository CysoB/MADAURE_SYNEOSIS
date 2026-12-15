"""Collect the four signal sources, store aggregates, raise inference anomalies."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from synoesis.alerts.defaults import DEFAULT_WATCHLISTS
from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import Source, Watchlist
from synoesis.signals.aisstream import AisBuffer
from synoesis.signals.ioda import DATASOURCES, fetch_country
from synoesis.signals.flights import WORLD_ZONES, describe_flight, notable_aircraft
from synoesis.signals.opensky import TokenCache, fetch_bbox
from synoesis.signals.portwatch import fetch_chokepoints
from synoesis.signals.store import (
    add_anomaly,
    add_signal,
    drop_vs_baseline,
    moving_average,
    purge_raw,
)

log = logging.getLogger(__name__)
SIGNAL_SOURCES = (
    ("signal-opensky", "OpenSky", "opensky"),
    ("signal-aisstream", "AISStream", "aisstream"),
    ("signal-ioda", "IODA", "ioda"),
    ("signal-portwatch", "PortWatch", "portwatch"),
)


def seed_sources(session: object) -> None:
    from sqlalchemy.orm import Session

    assert isinstance(session, Session)
    for source_id, name, kind in SIGNAL_SOURCES:
        if session.get(Source, source_id) is None:
            session.add(
                Source(
                    id=source_id,
                    name=name,
                    kind=kind,
                    schedule="0 * * * *",
                    status="active",
                    fetch_state={"connector_status": "active"},
                    license="public API",
                )
            )


def _set_status(session: object, source_id: str, status: str, error: str | None = None) -> None:
    from sqlalchemy.orm import Session

    assert isinstance(session, Session)
    row = session.get(Source, source_id)
    if row is None:
        return
    state = dict(row.fetch_state or {})
    state["connector_status"] = status
    row.fetch_state = state
    row.last_run_at = datetime.now(UTC)
    row.last_error = error
    if status == "active":
        row.last_success_at = datetime.now(UTC)
        row.status = "active"
    elif status == "degraded":
        row.status = "degraded"
    elif status == "disabled_missing_credentials":
        row.status = "retired"


def watch_boxes(session: object) -> list[tuple[str, list[float]]]:
    from sqlalchemy.orm import Session

    assert isinstance(session, Session)
    boxes: list[tuple[str, list[float]]] = []
    for watch in session.scalars(select(Watchlist).where(Watchlist.enabled.is_(True))):
        if watch.bbox:
            boxes.append((watch.name, list(watch.bbox)))
        for zone in watch.zones or []:
            if zone.get("bbox"):
                boxes.append((str(zone.get("name")), list(zone["bbox"])))
    if not boxes:
        for spec in DEFAULT_WATCHLISTS:
            if spec.get("bbox"):
                boxes.append((spec["name"], spec["bbox"]))
            for zone in spec.get("zones") or []:
                boxes.append((zone["name"], zone["bbox"]))
    seen = {name for name, _ in boxes}
    for name, bbox in WORLD_ZONES:
        if name not in seen:
            boxes.append((name, bbox))
    return boxes


def collect_opensky(settings: Settings, client: httpx.Client) -> dict[str, int]:
    stats = {"points": 0, "anomalies": 0}
    if not (settings.opensky_client_id and settings.opensky_client_secret.get_secret_value()):
        with session_scope() as session:
            _set_status(session, "signal-opensky", "disabled_missing_credentials")
        return stats
    cache = TokenCache()
    now = datetime.now(UTC)
    with session_scope() as session:
        boxes = watch_boxes(session)
        try:
            for zone, bbox in boxes:
                try:
                    result = fetch_bbox(settings, client, cache, bbox)
                except Exception as exc:
                    log.warning("OpenSky zone %s skipped: %s", zone, type(exc).__name__)
                    continue
                if result.retry_after:
                    _set_status(session, "signal-opensky", "degraded", "429")
                    stats["retry_after"] = int(result.retry_after)
                    return stats
                airborne = [a for a in result.aircraft if not a.on_ground]
                selected = notable_aircraft(airborne)
                add_signal(
                    session,
                    source="opensky",
                    signal_type="aircraft",
                    zone=zone,
                    ts=now,
                    value=float(len(airborne)),
                    attributes={"without_callsign": sum(1 for a in airborne if not a.callsign), "shown": len(selected)},
                )
                for plane in selected:
                    profile = describe_flight(
                        plane.callsign,
                        plane.heading,
                        plane.origin_country,
                        plane.altitude,
                        plane.squawk,
                    )
                    add_signal(
                        session,
                        source="opensky",
                        signal_type="aircraft",
                        zone=zone,
                        ts=now,
                        value=1.0,
                        raw=True,
                        lon=plane.lon,
                        lat=plane.lat,
                        attributes={
                            "icao24": plane.icao24,
                            "callsign": plane.callsign,
                            "heading": plane.heading,
                            "altitude": plane.altitude,
                            "velocity": plane.velocity,
                            "vertical_rate": plane.vertical_rate,
                            "squawk": plane.squawk,
                            "spi": plane.spi,
                            "origin_country": plane.origin_country,
                            "flight_type": profile["flight_type"],
                            "summary": profile["summary"],
                        },
                    )
                    stats["points"] += 1
                baseline = moving_average(session, "opensky", "aircraft", zone)
                drop = drop_vs_baseline(float(len(airborne)), float(baseline or 0))
                if drop:
                    add_anomaly(
                        session,
                        source="opensky",
                        signal_type="aircraft",
                        zone=zone,
                        ts=now,
                        value=float(len(airborne)),
                        baseline=baseline,
                        score=drop,
                        description=f"Chute du trafic aérien dans {zone}",
                    )
                    stats["anomalies"] += 1
            _set_status(session, "signal-opensky", "active")
        except Exception as exc:
            _set_status(session, "signal-opensky", "degraded", type(exc).__name__)
            log.warning("OpenSky collection failed: %s", type(exc).__name__)
    return stats


def collect_ais(settings: Settings) -> dict[str, int]:
    stats = {"points": 0, "anomalies": 0}
    key = settings.aisstream_api_key.get_secret_value()
    with session_scope() as session:
        if not key:
            _set_status(session, "signal-aisstream", "disabled_missing_credentials")
            return stats
        boxes = [[[bbox[1], bbox[0]], [bbox[3], bbox[2]]] for _, bbox in watch_boxes(session)]
    buffer = AisBuffer(settings.ais_buffer_max, settings.ais_decimate_s)
    try:
        import asyncio

        import websockets

        async def _collect() -> None:
            async with websockets.connect(settings.aisstream_url, open_timeout=15) as ws:
                await ws.send(buffer.subscription(key, boxes))
                deadline = datetime.now(UTC) + timedelta(seconds=20)
                while datetime.now(UTC) < deadline and len(buffer.items) < settings.ais_buffer_max:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=5)
                    except TimeoutError:
                        break
                    buffer.accept(raw if isinstance(raw, str) else raw.decode("utf-8"))

        asyncio.run(_collect())
    except Exception as exc:
        with session_scope() as session:
            _set_status(session, "signal-aisstream", "degraded", type(exc).__name__)
        log.warning("AISStream collection failed: %s", type(exc).__name__)
        return stats
    now = datetime.now(UTC)
    with session_scope() as session:
        by_zone = 0
        for vessel in buffer.items:
            add_signal(
                session,
                source="aisstream",
                signal_type="ais",
                zone="watch",
                ts=vessel.ts,
                value=1.0,
                raw=True,
                lon=vessel.lon,
                lat=vessel.lat,
                attributes={
                    "mmsi": vessel.mmsi,
                    "name": vessel.name,
                    "ship_type": vessel.ship_type,
                    "cog": vessel.cog,
                    "sog": vessel.sog,
                },
            )
            by_zone += 1
            stats["points"] += 1
        add_signal(
            session,
            source="aisstream",
            signal_type="ais",
            zone="watch",
            ts=now,
            value=float(by_zone),
        )
        _set_status(session, "signal-aisstream", "active")
    return stats


def collect_ioda(settings: Settings, client: httpx.Client) -> dict[str, int]:
    stats = {"points": 0, "anomalies": 0}
    countries = sorted({c for spec in DEFAULT_WATCHLISTS for c in spec.get("countries") or []})
    with session_scope() as session:
        try:
            drops: dict[str, int] = {c: 0 for c in countries}
            for country in countries:
                for datasource in DATASOURCES:
                    series = fetch_country(settings, client, country, datasource)
                    if not series:
                        continue
                    latest_ts, latest = series[-1]
                    add_signal(
                        session,
                        source="ioda",
                        signal_type=datasource,
                        zone=country,
                        ts=latest_ts,
                        value=latest,
                    )
                    stats["points"] += 1
                    values = [v for _, v in series]
                    baseline = sum(values[:-1]) / max(len(values) - 1, 1)
                    if drop_vs_baseline(latest, baseline, 0.35):
                        drops[country] += 1
                if drops[country] >= 2:
                    add_anomaly(
                        session,
                        source="ioda",
                        signal_type="connectivity",
                        zone=country,
                        ts=datetime.now(UTC),
                        value=float(drops[country]),
                        baseline=0.0,
                        score=drops[country] / len(DATASOURCES),
                        description=(
                            f"Chute simultanée de {drops[country]} signaux IODA en {country}"
                        ),
                    )
                    stats["anomalies"] += 1
            _set_status(session, "signal-ioda", "active")
        except Exception as exc:
            _set_status(session, "signal-ioda", "degraded", type(exc).__name__)
            log.warning("IODA collection failed: %s", type(exc).__name__)
    return stats


def collect_portwatch(settings: Settings, client: httpx.Client) -> dict[str, int]:
    stats = {"points": 0, "anomalies": 0}
    with session_scope() as session:
        try:
            rows = fetch_chokepoints(settings, client)
            latest: dict[str, tuple[datetime, float]] = {}
            for name, ts, value in rows:
                add_signal(
                    session,
                    source="portwatch",
                    signal_type="portwatch",
                    zone=name,
                    ts=ts,
                    value=value,
                )
                stats["points"] += 1
                previous = latest.get(name)
                if previous is None or ts > previous[0]:
                    latest[name] = (ts, value)
            session.flush()
            for name, (ts, value) in latest.items():
                baseline = moving_average(session, "portwatch", "portwatch", name, 28)
                drop = drop_vs_baseline(value, float(baseline or 0), 0.35)
                if drop:
                    add_anomaly(
                        session,
                        source="portwatch",
                        signal_type="portwatch",
                        zone=name,
                        ts=ts,
                        value=value,
                        baseline=baseline,
                        score=drop,
                        description=f"Passages sous la moyenne de 28 jours à {name}",
                    )
                    stats["anomalies"] += 1
            _set_status(session, "signal-portwatch", "active")
        except Exception as exc:
            _set_status(session, "signal-portwatch", "degraded", type(exc).__name__)
            log.warning("PortWatch collection failed: %s", type(exc).__name__)
    return stats


def run_cycle(settings: Settings) -> dict[str, dict[str, int] | int]:
    with session_scope() as session:
        seed_sources(session)
    headers = {"User-Agent": settings.user_agent}
    with httpx.Client(timeout=40, follow_redirects=True, headers=headers) as client:
        stats: dict[str, dict[str, int] | int] = {
            "opensky": collect_opensky(settings, client),
            "aisstream": collect_ais(settings),
            "ioda": collect_ioda(settings, client),
            "portwatch": collect_portwatch(settings, client),
        }
    with session_scope() as session:
        stats["purged_raw"] = purge_raw(session, settings.signals_raw_retention_days)
    return stats
