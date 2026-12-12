"""Map layers, timeline histogram, KPI and activity indicators. Every number comes from a
documented SQL query; none is produced by an LLM."""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import h3
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import Float, cast, func, select
from sqlalchemy.orm import aliased

from synoesis.agents.t0_queries import REF_DATE
from synoesis.api.queries import EVENT_LAT, EVENT_LON, EventFilters, event_ref_date
from synoesis.api.schemas import (
    KPI,
    Geometry,
    HeatPoint,
    Histogram,
    HistogramBin,
    KPIResponse,
    MapEvents,
    MapFeature,
    TopEntity,
    UnusualZone,
)
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.geo import centroid
from synoesis.core.models import Document, Entity, Event, Relation

router = APIRouter(tags=["analytics"])

Filters = Annotated[EventFilters, Depends()]
MAX_MAP_POINTS = 20_000


def h3_resolution(zoom: float) -> int:
    return max(1, min(7, int(zoom // 2) + 1))


@router.get("/map/events")
def map_events(filters: Filters, zoom: float = Query(2.0, ge=0, le=22)) -> MapEvents:
    """Light GeoJSON; above MAP_H3_THRESHOLD points, aggregated in H3 cells (zoom-dependent)."""
    ref = event_ref_date(filters.date_field)
    query = filters.apply(
        select(
            Event.id,
            Event.title,
            Event.category,
            Event.confirmation_level,
            Event.independent_origins,
            Event.precision,
            Event.country_code,
            ref.label("ref"),
            Event.created_at,
            EVENT_LAT,
            EVENT_LON,
        ).where(Event.geom.is_not(None))
    ).order_by(ref.desc())
    with session_scope(readonly=True) as session:
        rows = session.execute(query.limit(MAX_MAP_POINTS)).all()
    threshold = get_settings().map_h3_threshold
    if len(rows) <= threshold:
        features = [
            MapFeature(
                geometry=Geometry(coordinates=(r[10], r[9])),
                properties={
                    "id": str(r.id),
                    "title": r.title,
                    "category": r.category,
                    "confirmation_level": r.confirmation_level,
                    "independent_origins": r.independent_origins,
                    "precision": r.precision,
                    "country_code": r.country_code,
                    "ref_date": r.ref.isoformat() if r.ref else None,
                    "created_at": r.created_at.isoformat(),
                },
            )
            for r in rows
        ]
        return MapEvents(features=features, aggregated=False, total=len(rows))
    resolution = h3_resolution(zoom)
    cells: dict[str, list[str]] = defaultdict(list)
    for r in rows:
        cells[h3.latlng_to_cell(r[9], r[10], resolution)].append(r.category)
    features = []
    for cell, categories in cells.items():
        lat, lon = h3.cell_to_latlng(cell)
        features.append(
            MapFeature(
                geometry=Geometry(coordinates=(lon, lat)),
                properties={
                    "cell": cell,
                    "count": len(categories),
                    "category": Counter(categories).most_common(1)[0][0],
                },
            )
        )
    return MapEvents(features=features, aggregated=True, h3_resolution=resolution, total=len(rows))


class MapArc(BaseModel):
    source_id: str
    target_id: str
    source: tuple[float, float]
    target: tuple[float, float]
    weight: float


@router.get("/map/arcs")
def map_arcs(filters: Filters, limit: int = Query(500, ge=1, le=5000)) -> list[MapArc]:
    """`related_event` edges (current knowledge) between events matching the filters."""
    src, dst = aliased(Event), aliased(Event)
    visible = filters.apply(select(Event.id)).subquery()
    query = (
        select(
            Relation.src_event_id,
            Relation.dst_event_id,
            Relation.weight,
            func.ST_X(func.ST_Centroid(src.geom)),
            func.ST_Y(func.ST_Centroid(src.geom)),
            func.ST_X(func.ST_Centroid(dst.geom)),
            func.ST_Y(func.ST_Centroid(dst.geom)),
        )
        .join(src, src.id == Relation.src_event_id)
        .join(dst, dst.id == Relation.dst_event_id)
        .where(
            Relation.relation_type == "related_event",
            Relation.recorded_to.is_(None),
            src.geom.is_not(None),
            dst.geom.is_not(None),
            Relation.src_event_id.in_(select(visible.c.id)),
        )
        .order_by(Relation.weight.desc())
        .limit(limit)
    )
    with session_scope(readonly=True) as session:
        rows = session.execute(query).all()
    return [
        MapArc(source_id=str(a), target_id=str(b), weight=w, source=(x1, y1), target=(x2, y2))
        for a, b, w, x1, y1, x2, y2 in rows
    ]


@router.get("/map/heatmap")
def map_heatmap(filters: Filters) -> list[HeatPoint]:
    """One weighted point per event; weight grows with independent confirmation."""
    query = filters.apply(
        select(EVENT_LAT, EVENT_LON, Event.independent_origins).where(Event.geom.is_not(None))
    )
    with session_scope(readonly=True) as session:
        rows = session.execute(query.limit(MAX_MAP_POINTS)).all()
    return [HeatPoint(lat=lat, lon=lon, weight=1.0 + min(n, 5) * 0.5) for lat, lon, n in rows]


@router.get("/timeline/histogram")
def timeline_histogram(
    filters: Filters, interval: Literal["hour", "day", "week"] = "day"
) -> Histogram:
    bucket = func.date_trunc(interval, event_ref_date(filters.date_field)).label("bucket")
    query = filters.apply(select(bucket, func.count())).group_by(bucket).order_by(bucket)
    with session_scope(readonly=True) as session:
        rows = session.execute(query).all()
    return Histogram(
        interval=interval,
        date_field=filters.date_field,
        bins=[HistogramBin(start=start, count=n) for start, n in rows if start is not None],
    )


@router.get("/kpi")
def kpi(days: int = Query(7, ge=1, le=90)) -> KPIResponse:
    now = datetime.now(UTC)
    since = now - timedelta(days=days)
    with session_scope(readonly=True) as session:
        documents = session.scalar(
            select(func.count())
            .select_from(Document)
            .where(Document.duplicate_of.is_(None), Document.collected_at >= since)
        )
        active = session.scalar(
            select(func.count(func.distinct(Document.source_id))).where(
                Document.collected_at >= now - timedelta(days=7)
            )
        )
        by_category = dict(
            session.execute(
                select(Event.category, func.count())
                .where(Event.created_at >= since)
                .group_by(Event.category)
            ).all()
        )
        events = sum(by_category.values())
        corroborated = session.scalar(
            select(func.count())
            .select_from(Event)
            .where(Event.created_at >= since, Event.independent_origins >= 2)
        )
        lag_hours = session.scalar(
            select(
                func.percentile_cont(0.5).within_group(
                    cast(
                        func.extract("epoch", Document.collected_at - Document.published_at),
                        Float,
                    )
                )
                / 3600
            ).where(
                Document.collected_at >= since,
                Document.published_at.is_not(None),
                Document.published_at <= Document.collected_at,
            )
        )
    unusual = unusual_zones(hours=24)
    return KPIResponse(
        period_days=days,
        computed_at=now,
        kpis=[
            KPI(
                key="documents",
                label="Documents collectés",
                value=documents or 0,
                unit="documents",
                definition="Documents distincts après déduplication exacte, collectés sur la "
                "période.",
            ),
            KPI(
                key="active_sources",
                label="Sources actives",
                value=active or 0,
                unit="sources",
                definition="Sources ayant livré au moins un document dans les 7 derniers jours.",
            ),
            KPI(
                key="events",
                label="Événements détectés",
                value=events,
                unit="événements",
                definition="Événements créés sur la période, par catégorie.",
                breakdown={k: float(v) for k, v in by_category.items()},
            ),
            KPI(
                key="independent_confirmation",
                label="Confirmation indépendante",
                value=round(100 * (corroborated or 0) / events, 1) if events else None,
                unit="%",
                definition="Part des événements de la période soutenus par au moins deux "
                "origines indépendantes (les reprises d'une même dépêche comptent pour une).",
            ),
            KPI(
                key="unusual_activity",
                label="Activité inhabituelle",
                value=len(unusual),
                unit="zones",
                definition="Pays dont le nombre de documents des dernières 24 h dépasse la "
                "moyenne journalière des 7 jours précédents de plus de deux écarts-types "
                "(minimum 3 documents).",
                breakdown={z.country_code: z.ratio for z in unusual},
            ),
            KPI(
                key="freshness",
                label="Fraîcheur",
                value=round(lag_hours, 2) if lag_hours is not None else None,
                unit="heures",
                definition="Délai médian entre publication et collecte, sur la période.",
            ),
            KPI(
                key="predictive_performance",
                label="Performance prédictive",
                value=None,
                unit="Brier",
                definition="Brier score glissant sur 90 jours comparé à la climatologie. Non "
                "disponible avant le Forecast Engine (R6).",
            ),
        ],
    )


@router.get("/activity/unusual")
def unusual_zones(hours: int = Query(24, ge=1, le=168)) -> list[UnusualZone]:
    """Simple baseline for v0.2: last window vs daily counts of the 7 previous days."""
    now = datetime.now(UTC)
    window_start = now - timedelta(hours=hours)
    baseline_start = window_start - timedelta(days=7)
    country = func.unnest(Document.countries).label("country")
    day = func.date_trunc("day", REF_DATE).label("day")
    with session_scope(readonly=True) as session:
        recent: dict[str, int] = dict(
            session.execute(
                select(country, func.count())
                .where(Document.duplicate_of.is_(None), window_start <= REF_DATE)
                .group_by(country)
            ).all()
        )
        history = session.execute(
            select(country, day, func.count())
            .where(
                Document.duplicate_of.is_(None),
                baseline_start <= REF_DATE,
                window_start > REF_DATE,
            )
            .group_by(country, day)
        ).all()
    daily: dict[str, list[int]] = defaultdict(list)
    for code, _day, n in history:
        daily[code].append(n)
    zones = []
    for code, count in recent.items():
        counts = daily.get(code, []) + [0] * (7 - len(daily.get(code, [])))
        mean = statistics.fmean(counts) * hours / 24
        std = statistics.pstdev(counts) * hours / 24
        if count >= 3 and count > mean + 2 * std:
            point = centroid(code)
            zones.append(
                UnusualZone(
                    country_code=code,
                    last_24h=count,
                    daily_mean=round(mean, 2),
                    daily_std=round(std, 2),
                    ratio=round(count / mean, 2) if mean else float(count),
                    lat=point[0] if point else None,
                    lon=point[1] if point else None,
                )
            )
    return sorted(zones, key=lambda z: -z.ratio)


@router.get("/entities-top")
def top_entities(
    days: int = Query(7, ge=1, le=90),
    type: list[str] | None = Query(None),
    limit: int = Query(15, ge=1, le=100),
) -> list[TopEntity]:
    """Entities ranked by events they took part in over the period."""
    since = datetime.now(UTC) - timedelta(days=days)
    entity_id = func.unnest(Event.entity_ids).label("entity_id")
    counts = (
        select(entity_id, func.count().label("n"))
        .where(func.coalesce(Event.last_reported_at, Event.created_at) >= since)
        .group_by(entity_id)
        .subquery()
    )
    query = select(Entity, counts.c.n).join(counts, counts.c.entity_id == Entity.id)
    if type:
        query = query.where(Entity.entity_type.in_(type))
    with session_scope(readonly=True) as session:
        rows = session.execute(query.order_by(counts.c.n.desc()).limit(limit)).all()
    return [TopEntity(id=str(e.id), name=e.name, type=e.entity_type, mentions=n) for e, n in rows]
