"""Country profile: what the stored data say about a country, and what they do not say.

Everything is counted from the database. A day whose documents were not read is `None`,
never zero; SYNOESIS and VIEWS forecasts sit side by side and are never merged.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.agents.rating import rate_stored_claim
from synoesis.agents.schemas import ClaimRating
from synoesis.alerts.severity import severity_of
from synoesis.analysis.admiralty import effective_reliability
from synoesis.analysis.estimative import enforce_terms, term
from synoesis.core.geo import country_fr
from synoesis.core.models import (
    Claim,
    Document,
    Entity,
    Event,
    ExternalForecast,
    Forecast,
    ForecastQuestion,
    Mention,
    ProcessingStep,
    Scenario,
    Source,
)
from synoesis.forecast.external import DEFINITION, PROVIDER, now_month

DAYS = 90
RECENT_EVENTS = 12
ACTOR_TYPES = ("person", "organization", "armed_group")
# Data providers named in their own records: they describe the event, they are not in it.
PROVIDERS = ("UCDP", "GDELT", "ACLED", "VIEWS", "ReliefWeb", "GDACS", "EMSC")
_NAMES = """AF Afghanistan|DZ Algérie|AR Argentine|AU Australie|AT Autriche|BH Bahreïn|BE Belgique
BJ Bénin|BR Brésil|BF Burkina Faso|CM Cameroun|CA Canada|CF Centrafrique|TD Tchad|CN Chine
CD RD Congo|DJ Djibouti|EG Égypte|ER Érythrée|ET Éthiopie|FR France|DE Allemagne|GH Ghana
GN Guinée|IN Inde|IR Iran|IQ Irak|IL Israël|IT Italie|CI Côte d'Ivoire|JP Japon|JO Jordanie
KW Koweït|LB Liban|LY Libye|ML Mali|MR Mauritanie|MA Maroc|NE Niger|NG Nigeria|OM Oman
PS Palestine|QA Qatar|RU Russie|SA Arabie saoudite|SN Sénégal|SO Somalie|ES Espagne|SD Soudan
SS Soudan du Sud|SY Syrie|TG Togo|TN Tunisie|TR Turquie|UA Ukraine|AE Émirats arabes unis
GB Royaume-Uni|US États-Unis|YE Yémen"""
NAMES = {p[:2]: p[3:] for line in _NAMES.splitlines() for p in line.split("|")}


def country_name(code: str) -> str:
    return NAMES.get(code.upper()) or country_fr(code)


class ProfileEvent(BaseModel):
    id: str
    title: str
    category: str
    severity: str
    confirmation_level: str
    at: datetime | None
    place: str | None
    text: str  # wording of the source, quoted as such
    source_id: str
    source_name: str
    url: str
    published_at: datetime | None
    rating: ClaimRating
    status: str


class Actor(BaseModel):
    entity_id: str
    name: str
    kind: str
    documents: int


class DayCount(BaseModel):
    day: date
    events: int | None  # None: nothing published that day was read


class CategoryTrend(BaseModel):
    category: str
    last_30: int
    previous_30: int | None  # None: the period is not covered by the collection


class OwnForecast(BaseModel):
    id: str
    title: str
    issued_at: datetime
    resolves_at: datetime
    forecastable: bool
    probability: float | None
    term: str | None
    expected: float | None
    interval_low: float | None
    interval_high: float | None
    note: str | None


class ViewsForecast(BaseModel):
    month: date
    probability: float | None
    term: str | None
    expected_fatalities: float | None


class ProfileScenario(BaseModel):
    id: str
    kind: str
    title: str
    narrative: str
    probability_low: float | None
    probability_high: float | None
    term: str | None
    indicators: list[str]


class SourceCover(BaseModel):
    id: str
    name: str
    language: str | None
    country: str | None
    ownership: str | None
    reliability: str
    documents: int
    last_document_at: datetime | None


class CountryProfile(BaseModel):
    code: str
    name: str
    generated_at: datetime
    window_from: datetime
    window_to: datetime
    covered_from: datetime | None
    documents: int
    events: int
    recent: list[ProfileEvent]
    actors: list[Actor]
    daily: list[DayCount]
    categories: list[CategoryTrend]
    synoesis: list[OwnForecast]
    views: list[ViewsForecast]
    views_run: str | None
    views_definition: str
    scenarios: list[ProfileScenario]
    sources: list[SourceCover]
    gaps: list[str]


class CountrySummary(BaseModel):
    code: str
    name: str
    events: int
    forecasts: int
    sources: int


def summaries(session: Session) -> list[CountrySummary]:
    events = dict(
        session.execute(
            select(Event.country_code, func.count())
            .where(Event.country_code.is_not(None))
            .group_by(Event.country_code)
        ).all()
    )
    forecasts = dict(
        session.execute(
            select(ForecastQuestion.country_code, func.count())
            .where(ForecastQuestion.active.is_(True))
            .group_by(ForecastQuestion.country_code)
        ).all()
    )
    sources = dict(
        session.execute(
            select(Source.country, func.count())
            .where(Source.country.is_not(None), Source.status != "retired")
            .group_by(Source.country)
        ).all()
    )
    codes = {c for c in (*events, *forecasts, *sources) if c}
    rows = [
        CountrySummary(
            code=c,
            name=country_name(c),
            events=events.get(c, 0),
            forecasts=forecasts.get(c, 0),
            sources=sources.get(c, 0),
        )
        for c in codes
    ]
    return sorted(rows, key=lambda r: (-r.forecasts, -r.events, r.name))


def build_profile(session: Session, code: str, now: datetime | None = None) -> CountryProfile:
    code = code.upper()
    now = now or datetime.now(UTC)
    since = now - timedelta(days=DAYS)
    moment = func.coalesce(Event.last_reported_at, Event.time_from, Event.created_at)
    events = list(
        session.scalars(
            select(Event).where(Event.country_code == code, moment >= since).order_by(moment.desc())
        )
    )
    published = func.coalesce(Document.published_at, Document.collected_at)
    about = Document.countries.contains([code])
    documents = (
        session.scalar(select(func.count()).select_from(Document).where(about, published >= since))
        or 0
    )
    started = session.scalar(select(func.min(Document.collected_at)))
    sources = _sources(session, code, since)
    synoesis = _own_forecasts(session, code)
    views, run = _views(session, code)
    scenarios = _scenarios(session, code)
    profile = CountryProfile(
        code=code,
        name=country_name(code),
        generated_at=now,
        window_from=since,
        window_to=now,
        covered_from=started,
        documents=documents,
        events=len(events),
        recent=_recent(session, events),
        actors=_actors(session, code, since),
        daily=_daily(session, events, code, since, now),
        categories=_categories(events, now, started),
        synoesis=synoesis,
        views=views,
        views_run=run,
        views_definition=DEFINITION,
        scenarios=scenarios,
        sources=sources,
        gaps=[],
    )
    profile.gaps = _gaps(profile, started, since)
    return profile


def _recent(session: Session, events: list[Event]) -> list[ProfileEvent]:
    out = []
    for event in events[:RECENT_EVENTS]:
        row = session.execute(
            select(Claim, Document, Source)
            .join(Document, Document.id == Claim.document_id)
            .join(Source, Source.id == Document.source_id)
            .where(Claim.event_id == event.id, Document.injection_suspected.is_(False))
            .order_by(Document.published_at.desc().nulls_last())
            .limit(1)
        ).first()
        if row is None:
            continue  # nothing citable: the event is not stated
        claim, document, source = row
        out.append(
            ProfileEvent(
                id=str(event.id),
                title=event.title,
                category=event.category,
                severity=severity_of(
                    category=event.category,
                    confirmation=event.confirmation_level,
                    origins=event.independent_origins or 0,
                    contradictions=event.contradiction_count or 0,
                ),
                confirmation_level=event.confirmation_level,
                at=event.time_from or event.last_reported_at,
                place=event.place_name,
                text=claim.text,
                source_id=source.id,
                source_name=source.name,
                url=document.url,
                published_at=document.published_at,
                rating=rate_stored_claim(claim, source, event),
                status=claim.epistemic_status.value,
            )
        )
    return out


def _actors(session: Session, code: str, since: datetime) -> list[Actor]:
    count = func.count(func.distinct(Mention.document_id))
    rows = session.execute(
        select(Entity.id, Entity.name, Entity.entity_type, count)
        .join(Mention, Mention.entity_id == Entity.id)
        .join(Document, Document.id == Mention.document_id)
        .where(
            Document.countries.contains([code]),
            func.coalesce(Document.published_at, Document.collected_at) >= since,
            Entity.entity_type.in_(ACTOR_TYPES),
            Mention.text.not_in(PROVIDERS),
        )
        .group_by(Entity.id, Entity.name, Entity.entity_type)
        .order_by(count.desc(), Entity.name)
        .limit(12)
    ).all()
    return [Actor(entity_id=str(i), name=n, kind=k, documents=c) for i, n, k, c in rows]


def _daily(
    session: Session, events: list[Event], code: str, since: datetime, now: datetime
) -> list[DayCount]:
    published = func.coalesce(Document.published_at, Document.collected_at)
    day = func.date(func.timezone("UTC", published))
    read = set(
        session.scalars(
            select(day)
            .join(ProcessingStep, ProcessingStep.document_id == Document.id)
            .where(
                published >= since,
                ProcessingStep.step == "claims",
                ProcessingStep.detail.has_key("claims"),
            )
            .distinct()
        )
    )
    counts = Counter(
        (e.time_from or e.last_reported_at or e.created_at).astimezone(UTC).date() for e in events
    )
    days = [(since + timedelta(days=i + 1)).date() for i in range((now - since).days)]
    return [DayCount(day=d, events=counts[d] if d in read or counts[d] else None) for d in days]


def _categories(
    events: list[Event], now: datetime, started: datetime | None
) -> list[CategoryTrend]:
    last: Counter[str] = Counter()
    before: Counter[str] = Counter()
    for event in events:
        at = event.last_reported_at or event.time_from or event.created_at
        if at >= now - timedelta(days=30):
            last[event.category] += 1
        elif at >= now - timedelta(days=60):
            before[event.category] += 1
    covered = started is not None and started <= now - timedelta(days=60)
    return [
        CategoryTrend(category=c, last_30=last[c], previous_30=before[c] if covered else None)
        for c in sorted(set(last) | set(before), key=lambda c: -(last[c] + before[c]))
    ]


def _own_forecasts(session: Session, code: str) -> list[OwnForecast]:
    rows = session.execute(
        select(Forecast, ForecastQuestion.title)
        .join(ForecastQuestion, ForecastQuestion.id == Forecast.question_id)
        .where(ForecastQuestion.country_code == code, Forecast.details["mode"].astext == "live")
        .order_by(Forecast.issued_at.desc())
    ).all()
    latest: dict[str, tuple[Forecast, str]] = {}
    for row, title in rows:
        latest.setdefault(row.question_id, (row, title))
    return [
        OwnForecast(
            id=str(f.id),
            title=title,
            issued_at=f.issued_at,
            resolves_at=f.resolves_at,
            forecastable=f.forecastable,
            probability=f.probability,
            term=None if f.probability is None else term(f.probability),
            expected=f.expected,
            interval_low=f.interval_low,
            interval_high=f.interval_high,
            note=(f.details or {}).get("note"),
        )
        for f, title in latest.values()
    ]


def _views(session: Session, code: str) -> tuple[list[ViewsForecast], str | None]:
    rows = session.scalars(
        select(ExternalForecast)
        .where(
            ExternalForecast.provider == PROVIDER,
            ExternalForecast.country_code == code,
            ExternalForecast.target_month >= now_month(),
        )
        .order_by(ExternalForecast.run_id.desc(), ExternalForecast.target_month)
    ).all()
    run = rows[0].run_id if rows else None
    return [
        ViewsForecast(
            month=r.target_month,
            probability=r.probability,
            term=None if r.probability is None else term(r.probability),
            expected_fatalities=r.expected_fatalities,
        )
        for r in rows
        if r.run_id == run
    ], run


def _scenarios(session: Session, code: str) -> list[ProfileScenario]:
    rows = session.scalars(select(Scenario).order_by(Scenario.created_at.desc()).limit(200))
    mine = [r for r in rows if (r.scope or {}).get("country") == code]
    kept: dict[str, Scenario] = {}
    for row in mine:
        kept.setdefault(row.kind, row)
    out = []
    for row in kept.values():
        low, high = row.probability_low, row.probability_high
        middle = None if low is None or high is None else (low + high) / 2
        out.append(
            ProfileScenario(
                id=str(row.id),
                kind=row.kind,
                title=enforce_terms(row.title, middle),
                narrative=enforce_terms(row.narrative, middle),
                probability_low=low,
                probability_high=high,
                term=None if middle is None else term(middle),
                indicators=[_indicator(i) for i in row.indicators or []],
            )
        )
    return out


def _indicator(item: dict[str, Any]) -> str:
    parts = [str(item[k]) for k in ("name", "threshold") if item.get(k)]
    source = f" ({item['source']})" if item.get("source") else ""
    return " : ".join(parts) + source


def _sources(session: Session, code: str, since: datetime) -> list[SourceCover]:
    published = func.coalesce(Document.published_at, Document.collected_at)
    rows = session.execute(
        select(Source, func.count(Document.id), func.max(published))
        .join(Document, Document.source_id == Source.id)
        .where(Document.countries.contains([code]), published >= since)
        .group_by(Source.id)
        .order_by(func.count(Document.id).desc())
        .limit(40)
    ).all()
    return [
        SourceCover(
            id=s.id,
            name=s.name,
            language=s.language,
            country=s.country,
            ownership=s.ownership,
            reliability=effective_reliability(s.reliability_grade, s.reliability),
            documents=n,
            last_document_at=last,
        )
        for s, n, last in rows
    ]


def _gaps(profile: CountryProfile, started: datetime | None, since: datetime) -> list[str]:
    out = []
    if started is None:
        return ["Aucune collecte : rien ne peut être dit de ce pays."]
    if started > since:
        out.append(
            f"La collecte ne commence que le {started:%d/%m/%Y} : la fenêtre de {DAYS} jours "
            "n'est pas couverte en entier."
        )
    unread = sum(d.events is None for d in profile.daily)
    if unread:
        out.append(f"{unread} jour(s) sur {len(profile.daily)} sans aucun document lu.")
    if not any(s.country == profile.code for s in profile.sources):
        out.append("Aucune source du pays lui-même n'a parlé de lui sur la période.")
    languages = {s.language for s in profile.sources if s.language}
    if len(languages) == 1:
        out.append(f"Une seule langue de source : {next(iter(languages))}.")
    if not profile.synoesis:
        out.append("Aucune question de prévision n'est suivie pour ce pays.")
    if not profile.views:
        out.append("Aucune prévision VIEWS enregistrée pour ce pays.")
    if not profile.scenarios:
        out.append("Aucun scénario produit pour ce pays.")
    unnamed = sum(s.ownership is None for s in profile.sources)
    if unnamed:
        out.append(f"Type de propriétaire non renseigné pour {unnamed} source(s).")
    return out
