"""« Quoi de neuf au Niger ? » answered without any model: the stored events, worded by a fixed
template from the sentences of the sources, each with its citation and its confirmation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from synoesis.agents.router import Route
from synoesis.agents.schemas import AnswerClaim, Citation, EventEvidence, QAResponse
from synoesis.core.geo import country_fr
from synoesis.core.models import Event

DEFAULT_DAYS = 7
FACTS = 6
CANDIDATES = 200
CONFIRMATION = {
    "widely_reported": "largement rapporté", "corroborated": "recoupé",
    "single_source": "une seule source",
}  # fmt: skip


def _day(when: datetime | None) -> str:
    return when.strftime("%d/%m/%Y") if when else "date inconnue"


def answer_state(
    session: Session, question: str, route: Route, now: datetime | None = None
) -> QAResponse:
    from synoesis.briefs.daily import select_facts

    now = now or datetime.now(UTC)
    until = route.filters.date_to or now
    since = route.filters.date_from or until - timedelta(days=DEFAULT_DAYS)
    countries = route.filters.countries
    seen = Event.last_reported_at.between(since, until)
    scope: list[Any] = [seen]
    if countries:
        # A country only supposed from the outlet is too weak to answer about a country.
        scope += [
            Event.country_code.in_(countries),
            or_(Event.precision.is_(None), Event.precision != "media"),
        ]
    else:
        scope.append(Event.independent_origins >= 2)
    total = session.scalar(select(func.count()).select_from(Event).where(*scope)) or 0
    events = session.scalars(
        select(Event)
        .where(*scope)
        .order_by(Event.independent_origins.desc(), Event.last_reported_at.desc())
        .limit(CANDIDATES)
    ).all()
    facts = select_facts(session, since, until, FACTS, events)
    where = " et ".join(country_fr(c) for c in countries) if countries else "tous pays"
    base: dict[str, Any] = {
        "question": question, "tier": route.tier, "intent": route.intent, "flow": "state",
        "filters": route.filters.model_dump(mode="json"),
    }  # fmt: skip
    if not facts:
        return QAResponse(
            **base,
            answer=f"Aucun événement enregistré ({where}, du {_day(since)} au {_day(until)}).",
            abstained=True,
            abstention_reason="aucun événement avec une preuve citable sur cette période",
        )
    claims, sources, grouped, lines = [], {}, [], []
    for fact in facts:
        event = fact.event
        first = next(iter(fact.quotes))
        quote = " ".join((fact.quotes[first] or event.title).split())[:300]
        cited = [
            Citation(
                chunk_id=c.chunk_id, document_id=c.document_id, title=c.title, url=c.url,
                source_id=c.source_id, reliability=fact.reliability.get(c.source_id, "F"),
                published_at=c.published_at, excerpt=(fact.quotes.get(c.chunk_id) or "")[:400],
            )
            for c in fact.citations.values()
        ]  # fmt: skip
        sources.update({c.chunk_id: c for c in cited})
        state = CONFIRMATION.get(event.confirmation_level, event.confirmation_level)
        note = f"{state}, {event.independent_origins or 1} origine(s) indépendante(s)"
        if event.contradiction_count:
            note += f", {event.contradiction_count} contradiction(s) connue(s)"
        # The sentence of the source, quoted: nothing is reworded, nothing is stated as a fact.
        claims.append(
            AnswerClaim(
                text=quote, epistemic_status="reported_claim", citations=cited, note=note,
                verdict="supported",
            )
        )  # fmt: skip
        grouped.append(
            EventEvidence(
                event_id=str(event.id), title=event.title, category=event.category,
                confirmation_level=event.confirmation_level,  # type: ignore[arg-type]
                independent_origins=event.independent_origins or 1,
                contradiction_count=event.contradiction_count or 0,
                chunk_ids=[c.chunk_id for c in cited],
            )
        )  # fmt: skip
        lines.append(f"- {_day(event.time_from)} : « {quote} » ({state}, {cited[0].source_id})")
    head = (
        f"{total} événement(s) enregistré(s), {where}, du {_day(since)} au {_day(until)}. "
        f"Les {len(facts)} plus importants, dans les mots des sources :"
    )
    return QAResponse(
        **base,
        answer="\n".join([head, *lines]),
        claims=claims,
        sources=list(sources.values()),
        events=grouped,
    )
