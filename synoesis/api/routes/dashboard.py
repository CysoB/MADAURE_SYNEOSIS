"""Operational dashboard built only from stored corpus rows."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from synoesis.alerts.severity import severity_of
from synoesis.core.db import session_scope
from synoesis.core.geo import centroid
from synoesis.core.models import Alert, Claim, Document, Entity, Event, EventCorrelation, Scenario, Source

router = APIRouter(tags=["dashboard"])
FLOOR = datetime(2026, 9, 1, tzinfo=UTC)


@router.get("/dashboard")
def dashboard(
    days: int = Query(30, ge=1, le=180),
    country: str | None = None,
    category: str | None = None,
    source_id: str | None = None,
    severity: str | None = None,
) -> dict:
    since = max(FLOOR, datetime.now(UTC) - timedelta(days=days))
    with session_scope(readonly=True) as session:
        events_q = select(Event).where(Event.time_from.is_not(None), Event.time_from >= since)
        if country:
            events_q = events_q.where(Event.country_code == country.upper())
        if category:
            events_q = events_q.where(Event.category == category)
        events = list(session.scalars(events_q))
        claims = list(
            session.scalars(
                select(Claim).where(Claim.event_id.in_([event.id for event in events] or [__import__("uuid").uuid4()]))
            )
        )
        document_ids = {claim.document_id for claim in claims}
        if source_id:
            source_docs = {
                row.id
                for row in session.scalars(select(Document).where(Document.source_id == source_id))
            }
            events = [
                event
                for event in events
                if any(claim.event_id == event.id and claim.document_id in source_docs for claim in claims)
            ]
            claims = [claim for claim in claims if claim.event_id in {event.id for event in events}]
            document_ids = {claim.document_id for claim in claims}
        if severity:
            events = [
                event
                for event in events
                if severity_of(
                    category=event.category,
                    confirmation=event.confirmation_level,
                    origins=event.independent_origins or 0,
                    contradictions=event.contradiction_count or 0,
                )
                == severity
            ]
            kept = {event.id for event in events}
            claims = [claim for claim in claims if claim.event_id in kept]
            document_ids = {claim.document_id for claim in claims}
        documents = len(document_ids)
        if not source_id and not severity and not country and not category:
            documents = session.scalar(
                select(func.count()).select_from(Document).where(
                    func.coalesce(Document.published_at, Document.collected_at) >= since
                )
            ) or 0
        sources = session.scalar(select(func.count()).select_from(Source).where(Source.status == "active")) or 0
        source_rows = [
            {"id": row.id, "name": row.name}
            for row in session.scalars(
                select(Source)
                .where(Source.id.in_(select(Document.source_id).distinct()))
                .order_by(Source.name)
            )
        ]
        alerts = list(session.scalars(select(Alert).where(Alert.status != "archived")))
        alert_event_ids = []
        for alert in alerts:
            raw = (alert.payload or {}).get("event_id")
            if isinstance(raw, str):
                try:
                    alert_event_ids.append(__import__("uuid").UUID(raw))
                except ValueError:
                    pass
        alert_events = {
            row.id: row
            for row in session.scalars(select(Event).where(Event.id.in_(alert_event_ids or [__import__("uuid").uuid4()])))
        }
        correlations = session.scalar(
            select(func.count()).select_from(EventCorrelation).where(EventCorrelation.recorded_to.is_(None))
        ) or 0
        scenarios = session.scalar(select(func.count()).select_from(Scenario)) or 0
        entity_ids = {node for event in events for node in (event.entity_ids or [])}
        entities = {
            row.id: row
            for row in session.scalars(select(Entity).where(Entity.id.in_(entity_ids or {__import__("uuid").uuid4()})))
        }
    by_category: Counter[str] = Counter(event.category for event in events)
    by_country: Counter[str] = Counter(event.country_code or "inconnu" for event in events)
    by_day: Counter[str] = Counter(event.time_from.date().isoformat() for event in events if event.time_from)
    mentions: dict[str, dict] = {}
    docs_for: dict[str, set[str]] = defaultdict(set)
    docs_by_event: dict[object, set[str]] = defaultdict(set)
    for claim in claims:
        if claim.event_id is not None:
            docs_by_event[claim.event_id].add(str(claim.document_id))
    for event in events:
        for node in event.entity_ids or []:
            entity = entities.get(node)
            if entity is None:
                continue
            key = str(entity.id)
            row = mentions.setdefault(
                key,
                {
                    "id": key,
                    "name": entity.name,
                    "type": entity.entity_type,
                    "mentions": 0,
                    "events": 0,
                    "titles": [],
                },
            )
            row["mentions"] += 1
            row["events"] += 1
            if len(row["titles"]) < 3:
                row["titles"].append({"id": str(event.id), "title": event.title})
            docs_for[key].update(docs_by_event.get(event.id) or {str(event.id)})
    ranked = sorted(mentions.values(), key=lambda row: row["mentions"], reverse=True)
    for row in ranked:
        row["documents"] = len(docs_for[row["id"]])
    countries = []
    for code, count in by_country.most_common(12):
        point = centroid(code) if code != "inconnu" else None
        local = [event for event in events if (event.country_code or "inconnu") == code]
        countries.append(
            {
                "country": code,
                "events": count,
                "categories": Counter(event.category for event in local).most_common(3),
                "lat": point[0] if point else None,
                "lon": point[1] if point else None,
            }
        )
    priority = []
    for event in events:
        event_severity = severity_of(
            category=event.category,
            confirmation=event.confirmation_level,
            origins=event.independent_origins or 0,
            contradictions=event.contradiction_count or 0,
        )
        priority.append(
            {
                "id": str(event.id),
                "title": event.title,
                "category": event.category,
                "severity": event_severity,
                "confirmation": event.confirmation_level,
                "country": event.country_code,
                "time": event.time_from.isoformat() if event.time_from else None,
            }
        )
    rank = {"critical": 0, "high": 1, "moderate": 2, "low": 3, "info": 4}
    priority.sort(key=lambda row: (rank.get(row["severity"], 9), row["time"] or ""), reverse=False)
    by_priority: dict[str, list] = defaultdict(list)
    for row in priority:
        if len(by_priority[row["category"]]) < 3:
            by_priority[row["category"]].append(row)
    alert_rows = []
    for alert in alerts:
        raw = (alert.payload or {}).get("event_id")
        linked = None
        if isinstance(raw, str):
            try:
                linked = alert_events.get(__import__("uuid").UUID(raw))
            except ValueError:
                linked = None
        alert_severity = alert.severity
        if linked is not None:
            alert_severity = severity_of(
                category=linked.category,
                confirmation=linked.confirmation_level,
                origins=linked.independent_origins or 0,
                contradictions=linked.contradiction_count or 0,
            )
        alert_rows.append(
            {
                "id": str(alert.id),
                "title": alert.title,
                "severity": alert_severity,
                "status": alert.status,
                "event_id": raw if isinstance(raw, str) else None,
            }
        )
    filtered = bool(country or category or source_id or severity)
    if filtered:
        kept_events = {str(event.id) for event in events}
        alert_rows = [row for row in alert_rows if row["event_id"] in kept_events]
    high_alerts = [row for row in alert_rows if row["severity"] in {"critical", "high", "warning"}]
    return {
        "period_start": since.isoformat(),
        "note": "Les chiffres viennent du corpus collecté. Une donnée absente est indiquée, elle n'est pas remplacée.",
        "kpis": {
            "documents": documents,
            "events": len(events),
            "alerts_open": sum(1 for row in alert_rows if row["status"] == "new"),
            "alerts_high": len(high_alerts),
            "countries": len([code for code in by_country if code != "inconnu"]),
            "entities": len(mentions),
            "sources_active": sources,
            "correlations": correlations,
            "scenarios": scenarios,
        },
        "categories": by_category.most_common(),
        "timeline": sorted(by_day.items()),
        "countries": countries,
        "entities": ranked[:12],
        "people": [row for row in ranked if row["type"] == "person"][:8],
        "organizations": [row for row in ranked if row["type"] in {"organization", "armed_group"}][:8],
        "priority": dict(by_priority),
        "alerts": high_alerts[:8],
        "source_filter": source_id,
        "sources": source_rows,
        "missing": (
            ([] if events else ["Aucun événement dans la période et les filtres demandés."])
            + (["Les alertes sans événement lié restent hors du filtre."] if filtered else [])
        ),
    }
