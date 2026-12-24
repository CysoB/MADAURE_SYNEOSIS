"""Database-backed implementation of the T2 tools. Read-only: every query runs on the
agents' read-only role."""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from synoesis.agents.evidence import event_index
from synoesis.agents.t1_research import ResearchAgent
from synoesis.agents.t2.protocol import Evidence
from synoesis.agents.t2.tools import ToolArgs
from synoesis.analysis.admiralty import effective_by_source
from synoesis.core.models import (
    Claim,
    Document,
    Entity,
    Event,
    Forecast,
    ForecastQuestion,
    SignalAnomaly,
)
from synoesis.enrich.text import norm_name
from synoesis.graph.repository import PostgresGraphRepository

SessionFactory = Callable[[], AbstractContextManager[Session]]
_WORD = re.compile(r"[\w'-]{4,}", re.U)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _event_evidence(e: Event, source_id: str | None = None) -> Evidence:
    when = e.time_from.date().isoformat() if e.time_from else "date inconnue"
    text = (
        f"{e.title}. {e.description or ''} Lieu : {e.place_name or e.country_code or '?'} "
        f"({e.precision}). Date : {when}. Catégorie : {e.category}. Confirmation : "
        f"{e.confirmation_level} ({e.independent_origins} origine(s) indépendante(s))."
    )
    return Evidence(
        id=f"event:{e.id}",
        kind="event",
        text=text[:1500],
        source_id=source_id,
        published_at=_iso(e.first_reported_at),
        title=e.title[:300],
        event_id=str(e.id),
        independent_origins=e.independent_origins or 1,
        contradiction_count=e.contradiction_count or 0,
        origin_cluster_id=f"event:{e.id}",
    )


def _events_evidence(session: Session, query: Any) -> list[Evidence]:
    """An event is graded by the most reliable source reporting it, not as unknown."""
    events = list(session.scalars(query))
    rows = session.execute(
        select(Claim.event_id, Document.source_id)
        .join(Document, Document.id == Claim.document_id)
        .where(Claim.event_id.in_([e.id for e in events]))
        .distinct()
    ).all()
    grades = effective_by_source(session, {source for _, source in rows}) if rows else {}
    best: dict[Any, str] = {}
    for event_id, source in sorted(rows, key=lambda r: (grades.get(r[1], "F"), r[1])):
        best.setdefault(event_id, source)
    return [_event_evidence(e, best.get(e.id)) for e in events]


class DbToolbox:
    def __init__(
        self, agent: ResearchAgent, session: SessionFactory, window_days: int = 30
    ) -> None:
        self.agent = agent
        self.session = session
        self.window_days = window_days

    # --- research --------------------------------------------------------------------------

    def hybrid_search(self, args: ToolArgs) -> list[Evidence]:
        chunks = self.agent.retrieve(args.query, args.filters)
        if not chunks and not args.filters.include_probation:
            # Most local sources of a country may still be on probation: better read them,
            # with their own grade, than answer that nothing exists.
            wider = args.filters.model_copy(update={"include_probation": True})
            chunks = self.agent.retrieve(args.query, wider)
        with self.session() as session:
            index = event_index(session, [c.chunk_id for c in chunks]) if chunks else {}
        out = []
        for c in chunks:
            event = index.get(c.chunk_id)
            out.append(
                Evidence(
                    id=c.chunk_id,
                    kind="chunk",
                    text=c.text,
                    source_id=c.source_id,
                    origin_cluster_id=c.origin_cluster_id,
                    reliability=c.reliability,
                    published_at=_iso(c.published_at),
                    url=c.url,
                    title=c.title,
                    event_id=event.event_id if event else None,
                    independent_origins=event.independent_origins if event else 1,
                    contradiction_count=event.contradiction_count if event else 0,
                )
            )
        return out[: args.limit + 4]

    def _events_query(self, args: ToolArgs) -> Any:
        since = args.filters.date_from or datetime.now(UTC) - timedelta(days=self.window_days)
        query = select(Event).where(Event.time_from >= since)
        if args.filters.countries:
            query = query.where(Event.country_code.in_(args.filters.countries))
        return query

    def events_search(self, args: ToolArgs) -> list[Evidence]:
        words = [w for w in _WORD.findall(args.query) if not w.isdigit()][:8]
        query = self._events_query(args)
        if words and not args.filters.countries:
            query = query.where(or_(*(Event.title.ilike(f"%{w}%") for w in words)))
        query = query.order_by(Event.independent_origins.desc(), Event.time_from.desc())
        with self.session() as session:
            return _events_evidence(session, query.limit(args.limit))

    def entity_card(self, args: ToolArgs) -> list[Evidence]:
        if not args.entity_ids:
            return []
        with self.session() as session:
            rows = session.scalars(select(Entity).where(Entity.id.in_(args.entity_ids))).all()
            return [
                Evidence(
                    id=f"entity:{e.id}",
                    kind="relation",
                    text=f"{e.name} ({e.entity_type}) : {e.description or 'sans description'}. "
                    f"{e.mention_count} mention(s), Wikidata {e.wikidata_qid or 'non lié'}.",
                    origin_cluster_id=f"entity:{e.id}",
                    tainted=True,
                )
                for e in rows
            ]

    # --- correlation -----------------------------------------------------------------------

    def graph_neighbors(self, args: ToolArgs) -> list[Evidence]:
        out: list[Evidence] = []
        with self.session() as session:
            repo = PostgresGraphRepository(session, max_nodes=60)
            for entity_id in args.entity_ids[:3]:
                sub = repo.neighbors(entity_id, 1, None, None)
                labels = {n.id: n.label for n in sub.nodes}
                for edge in sorted(sub.edges, key=lambda e: -e.weight)[: args.limit]:
                    out.append(
                        Evidence(
                            id=f"relation:{edge.id}",
                            kind="relation",
                            text=f"{labels.get(edge.src, edge.src)} "
                            f"—{edge.label or edge.relation_type}→ "
                            f"{labels.get(edge.dst, edge.dst)} (poids {edge.weight:.1f}, "
                            f"statut {edge.epistemic_status}).",
                            published_at=_iso(edge.valid_from),
                            origin_cluster_id=f"relation:{edge.id}",
                        )
                    )
        return out

    def graph_path(self, args: ToolArgs) -> list[Evidence]:
        if len(args.entity_ids) < 2:
            return []
        with self.session() as session:
            repo = PostgresGraphRepository(session, max_nodes=60)
            sub = repo.path(args.entity_ids[0], args.entity_ids[1], 3, None)
        if sub is None:
            return []
        labels = {n.id: n.label for n in sub.nodes}
        chain = " ; ".join(
            f"{labels.get(e.src, e.src)} —{e.relation_type}→ {labels.get(e.dst, e.dst)}"
            for e in sub.edges
        )
        return [
            Evidence(
                id=f"path:{args.entity_ids[0]}:{args.entity_ids[1]}",
                kind="relation",
                text=f"Chemin dans le graphe : {chain}",
            )
        ]

    def events_nearby(self, args: ToolArgs) -> list[Evidence]:
        query = self._events_query(args).order_by(Event.time_from.desc())
        with self.session() as session:
            return _events_evidence(session, query.limit(args.limit))

    def signals_zone(self, args: ToolArgs) -> list[Evidence]:
        since = datetime.now(UTC) - timedelta(days=7)
        query = select(SignalAnomaly).where(SignalAnomaly.ts >= since)
        if args.filters.countries:
            query = query.where(
                or_(*(SignalAnomaly.zone.ilike(f"%{c}%") for c in args.filters.countries))
            )
        with self.session() as session:
            rows = session.scalars(
                query.order_by(SignalAnomaly.score.desc()).limit(args.limit)
            ).all()
            return [
                Evidence(
                    id=f"signal:{a.id}",
                    kind="signal",
                    text=f"Anomalie {a.source}/{a.signal_type} dans {a.zone} le "
                    f"{a.ts.date().isoformat()} : {a.description} (inférence, ne confirme "
                    "aucun événement à elle seule).",
                    published_at=_iso(a.ts),
                    origin_cluster_id=f"signal:{a.source}",
                )
                for a in rows
            ]

    # --- foresight -------------------------------------------------------------------------

    def forecasts(self, args: ToolArgs) -> list[Evidence]:
        query = (
            select(Forecast, ForecastQuestion)
            .join(ForecastQuestion, ForecastQuestion.id == Forecast.question_id)
            .where(Forecast.resolved_at.is_(None))
            .order_by(Forecast.issued_at.desc())
        )
        if args.filters.countries:
            query = query.where(ForecastQuestion.country_code.in_(args.filters.countries))
        with self.session() as session:
            rows = session.execute(query.limit(args.limit)).all()
            out = []
            for f, q in rows:
                if not f.forecastable:
                    text = f"{q.title} : non prévisible (historique insuffisant)."
                else:
                    text = (
                        f"Prévision {f.model} émise le {f.issued_at.date().isoformat()} : "
                        f"{q.title} — probabilité {f.probability:.0%} "
                        f"(intervalle {f.interval_low:.0f}–{f.interval_high:.0f} événements, "
                        f"attendu {f.expected:.1f}), "
                        f"résolution le {f.resolves_at.date().isoformat()}."
                    )
                out.append(
                    Evidence(
                        id=f"forecast:{f.id}",
                        kind="forecast",
                        text=text,
                        published_at=_iso(f.issued_at),
                        origin_cluster_id=f"forecast:{f.id}",
                        probability=f.probability if f.forecastable else None,
                        tainted=False,
                    )
                )
            return out


def entity_resolver(session: SessionFactory, max_entities: int = 4) -> Callable[[str], list[str]]:
    """Entities whose name appears in the question (most mentioned first)."""

    def resolve(text: str) -> list[str]:
        normalized = f" {norm_name(text)} "
        with session() as s:
            rows = s.execute(
                select(Entity.id, Entity.name)
                .where(Entity.mention_count >= 2, func.length(Entity.name) >= 3)
                .order_by(Entity.mention_count.desc())
                .limit(3000)
            ).all()
        found = [str(i) for i, name in rows if f" {norm_name(name)} " in normalized]
        return found[:max_entities]

    return resolve
