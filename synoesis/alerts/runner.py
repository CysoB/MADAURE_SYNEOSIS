"""Seed default watchlists, evaluate rules, persist alerts and notify."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from synoesis.alerts.defaults import DEFAULT_WATCHLISTS
from synoesis.alerts.engine import Candidate, cooled_down, matches_watchlist
from synoesis.alerts.ntfy import RateWindow, send
from synoesis.analytics.surprise import assess
from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.geo import centroid
from synoesis.core.models import (
    CONFIRMATION_CHANGED,
    Alert,
    Contradiction,
    Event,
    EventUpdate,
    Scenario,
    SignalAnomaly,
    Watchlist,
)

log = logging.getLogger(__name__)
EVENTS_MAX = 5000
CONFIRMATIONS_MAX = 20  # of one watchlist and one day: the most recent ones
_window = RateWindow(30)


def seed_watchlists(session: Session) -> int:
    created = 0
    for spec in DEFAULT_WATCHLISTS:
        exists = session.scalar(select(Watchlist.id).where(Watchlist.name == spec["name"]))
        if exists:
            continue
        session.add(Watchlist(**spec, enabled=True))
        created += 1
    return created


def _event_point(event: Event) -> tuple[float | None, float | None]:
    if event.country_code:
        point = centroid(event.country_code)
        if point:
            lat, lon = point
            return lon, lat
    return None, None


def _recent_alert(session: Session, dedup_key: str) -> Alert | None:
    return session.scalar(
        select(Alert).where(Alert.dedup_key == dedup_key).order_by(Alert.updated_at.desc()).limit(1)
    )


def _emit(
    session: Session, watchlist: Watchlist, candidate: Candidate, cooldown: int
) -> Alert | None:
    previous = _recent_alert(session, candidate.dedup_key)
    if previous is not None and not cooled_down(previous.updated_at, cooldown):
        previous.occurrences += 1
        previous.updated_at = datetime.now(UTC)
        return None
    alert = Alert(
        watchlist_id=watchlist.id,
        rule=candidate.rule,
        severity=candidate.severity,
        dedup_key=candidate.dedup_key,
        group_key=candidate.group_key,
        title=candidate.title,
        body=candidate.body,
        payload=candidate.payload,
        status="new",
    )
    session.add(alert)
    session.flush()
    return alert


def collect_candidates(session: Session, watchlist: Watchlist, since: datetime) -> list[Candidate]:
    out: list[Candidate] = []
    # The newest first: if a day ever goes over the limit, what is left out is the oldest.
    events = list(
        session.scalars(
            select(Event)
            .where(Event.created_at >= since)
            .order_by(Event.created_at.desc())
            .limit(EVENTS_MAX)
        )
    )
    for event in events:
        lon, lat = _event_point(event)
        if not matches_watchlist(
            watchlist,
            country=event.country_code,
            category=event.category,
            title=event.title,
            lon=lon,
            lat=lat,
            entity_ids=[str(item) for item in (event.entity_ids or [])],
            confidence=event.confidence,
        ):
            continue
        from synoesis.alerts.severity import confidence_of, severity_of, urgency_of

        out.append(
            Candidate(
                rule="new_event",
                severity=severity_of(
                    category=event.category,
                    confirmation=event.confirmation_level,
                    origins=event.independent_origins or 0,
                    contradictions=event.contradiction_count or 0,
                ),
                dedup_key=f"event:{watchlist.id}:{event.id}",
                group_key=f"event:{event.id}",
                title=event.title,
                body=(
                    f"{event.title}. Pays {event.country_code or 'non établi'}. "
                    f"{event.independent_origins or 0} origine(s) indépendante(s). "
                    f"Confirmation {event.confirmation_level}."
                ),
                payload={
                    "event_id": str(event.id),
                    "country": event.country_code,
                    "category": event.category,
                    "confidence": confidence_of(
                        event.confirmation_level, event.independent_origins or 0
                    ),
                    "urgency": urgency_of(event.last_reported_at or event.first_reported_at),
                    "reason": "Événement retenu par la zone, les entités ou les mots-clés "
                    "de la watchlist.",
                },
            )
        )
    updates = session.execute(
        select(EventUpdate, Event)
        .join(Event, Event.id == EventUpdate.event_id)
        .where(EventUpdate.at >= since, EventUpdate.kind == CONFIRMATION_CHANGED)
        .order_by(EventUpdate.at.desc())
    ).all()
    told: set[uuid.UUID] = set()
    for _update, event in updates:
        if event.id in told:  # several changes of one event: its level now says it all
            continue
        if len(told) >= CONFIRMATIONS_MAX:
            break
        lon, lat = _event_point(event)
        if not matches_watchlist(
            watchlist,
            country=event.country_code,
            category=event.category,
            title=event.title,
            lon=lon,
            lat=lat,
        ):
            continue
        told.add(event.id)
        out.append(
            Candidate(
                rule="confirmation_change",
                severity="info",
                dedup_key=f"confirm:{watchlist.id}:{event.id}:{event.confirmation_level}",
                group_key=f"{watchlist.id}:{event.country_code}:confirm",
                title=f"Confirmation : {event.title}",
                body=f"Niveau {event.confirmation_level}.",
                payload={"event_id": str(event.id), "level": event.confirmation_level},
            )
        )
    contradictions = session.execute(
        select(Contradiction, Event)
        .join(Event, Event.id == Contradiction.event_id)
        .where(Contradiction.detected_at >= since)
    ).all()
    for contradiction, event in contradictions:
        lon, lat = _event_point(event)
        if matches_watchlist(
            watchlist,
            country=event.country_code,
            category=event.category,
            title=event.title,
            lon=lon,
            lat=lat,
        ):
            out.append(
                Candidate(
                    rule="contradiction",
                    severity="warning",
                    dedup_key=f"contradiction:{watchlist.id}:{contradiction.id}",
                    group_key=f"{watchlist.id}:{event.country_code}:contradiction",
                    title=f"Contradiction : {event.title}",
                    body="Nouvelle contradiction sur un événement suivi.",
                    payload={"event_id": str(event.id), "contradiction_id": str(contradiction.id)},
                )
            )
    if watchlist.countries:
        window_start = datetime.now(UTC) - timedelta(hours=24)
        history_start = window_start - timedelta(days=28)
        for country in watchlist.countries:
            count = (
                session.scalar(
                    select(func.count())
                    .select_from(Event)
                    .where(Event.country_code == country, Event.created_at >= window_start)
                )
                or 0
            )
            history = (
                session.scalar(
                    select(func.count())
                    .select_from(Event)
                    .where(
                        Event.country_code == country,
                        Event.created_at >= history_start,
                        Event.created_at < window_start,
                    )
                )
                or 0
            )
            first = session.scalar(
                select(func.min(Event.created_at)).where(Event.country_code == country)
            )
            history_days = (
                (window_start - first).total_seconds() / 86400 if first is not None else 0.0
            )
            surprise = assess(int(count), int(history), history_days, 24)
            if surprise.status == "unusual":
                out.append(
                    Candidate(
                        rule="poisson_surprise",
                        severity="critical",
                        dedup_key=f"surprise:{watchlist.id}:{country}:{window_start.date()}",
                        group_key=f"{watchlist.id}:{country}:surprise",
                        title=f"Activité inhabituelle — {country}",
                        body=f"{count} événements, surprise {surprise.surprise:.0%}.",
                        payload={"country": country, "surprise": surprise.surprise},
                    )
                )
    anomalies = list(
        session.scalars(select(SignalAnomaly).where(SignalAnomaly.ts >= since).limit(100))
    )
    for anomaly in anomalies:
        if watchlist.signal_types and anomaly.signal_type not in watchlist.signal_types:
            continue
        zone_hit = anomaly.zone in {z.get("name") for z in watchlist.zones or []}
        country_hit = anomaly.zone in (watchlist.countries or [])
        if (watchlist.countries or watchlist.zones) and not (zone_hit or country_hit):
            continue
        out.append(
            Candidate(
                rule="signal_anomaly",
                severity="warning",
                dedup_key=f"anomaly:{watchlist.id}:{anomaly.id}",
                group_key=f"{watchlist.id}:{anomaly.zone}:signal",
                title=f"Anomalie de signal — {anomaly.zone}",
                body=anomaly.description + " (inférence, ne confirme aucun événement).",
                payload={"anomaly_id": str(anomaly.id), "confirms_event": False},
            )
        )
    scenarios = list(
        session.scalars(select(Scenario).order_by(Scenario.created_at.desc()).limit(30))
    )
    for scenario in scenarios:
        country = str((scenario.scope or {}).get("country") or "")
        if watchlist.countries and country not in watchlist.countries:
            continue
        for indicator in scenario.indicators or []:
            name = str(indicator.get("name", "indicateur"))
            out.append(
                Candidate(
                    rule="foresight_indicator",
                    severity="info",
                    dedup_key=f"indicator:{watchlist.id}:{scenario.id}:{name}",
                    group_key=f"{watchlist.id}:{country}:indicator",
                    title=f"Indicateur Foresight — {name}",
                    body=str(indicator.get("threshold", "")),
                    payload={"scenario_id": str(scenario.id), "indicator": indicator},
                )
            )
    return out


def run_cycle(settings: Settings, notify: bool = True) -> dict[str, int]:
    stats = {"watchlists": 0, "created": 0, "notified": 0, "seeded": 0}
    since = datetime.now(UTC) - timedelta(hours=24)
    pending: list[Alert] = []
    with session_scope() as session:
        stats["seeded"] = seed_watchlists(session)
        watchlists = list(session.scalars(select(Watchlist).where(Watchlist.enabled.is_(True))))
        stats["watchlists"] = len(watchlists)
        for watchlist in watchlists:
            for candidate in collect_candidates(session, watchlist, since):
                alert = _emit(session, watchlist, candidate, settings.alert_cooldown_minutes)
                if alert is not None:
                    stats["created"] += 1
                    pending.append(alert)
        critical = [
            (a.id, a.title, a.body, a.severity) for a in pending if a.severity == "critical"
        ]
    # Written first, sent next: a notification never speaks of an alert that does not exist.
    sent = []
    _window.limit = settings.ntfy_max_per_hour
    for alert_id, title, body, severity in critical if notify else []:
        click = f"{settings.app_public_url.rstrip('/')}/alerts?alert={alert_id}"
        if send(settings, title, body, severity, click, window=_window):
            sent.append(alert_id)
    if sent:
        with session_scope() as session:
            session.execute(
                update(Alert).where(Alert.id.in_(sent)).values(notified_at=datetime.now(UTC))
            )
    stats["notified"] = len(sent)
    return stats


def send_digest(settings: Settings) -> int:
    """Daily summary of non-critical alerts that have not been notified yet."""
    sent = 0
    with session_scope() as session:
        rows = list(
            session.scalars(
                select(Alert).where(Alert.notified_at.is_(None), Alert.severity != "critical")
            )
        )
        if not rows:
            return 0
        body = "\n".join(f"- {a.title}" for a in rows[:20])
        click = f"{settings.app_public_url.rstrip('/')}/alerts"
        if send(settings, "SYNOESIS — résumé quotidien", body, "info", click, window=_window):
            now = datetime.now(UTC)
            for alert in rows:
                alert.notified_at = now
            sent = 1
    return sent
