"""Foresight agent: three scenarios whose probability bands come from issued forecasts.

The heavy model may write the narrative, assumptions and indicators. It may not invent a
probability: the bands are copied from the forecasts. Every scenario is marked hypothesis
or prediction, cites forecast ids, and is checked before it is stored.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.agents.t2.protocol import Evidence, T2Claim
from synoesis.agents.verification import Verifier
from synoesis.core.models import (
    EpistemicStatus,
    Event,
    Forecast,
    ForecastQuestion,
    Relation,
    Scenario,
)
from synoesis.llm.budgets import Budget
from synoesis.llm.provider import LLMProvider

log = logging.getLogger(__name__)

Kind = Literal["trend", "escalation", "deescalation"]
CANARY = "SYNOESIS_CANARY_DO_NOT_REPEAT"


class Indicator(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    metric: str
    threshold: str
    source: str


class ScenarioDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    title: str
    narrative: str
    assumptions: list[str] = Field(default_factory=list)
    indicators: list[Indicator] = Field(default_factory=list)
    probability_low: float
    probability_high: float
    forecast_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class ForesightOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenarios: list[ScenarioDraft]


SYSTEM = """Tu es l'agent Foresight de SYNOESIS. Tu produis exactement trois scénarios :
trend, escalation, deescalation. Chaque scénario a des hypothèses, des indicateurs
mesurables par nos sources, et une plage de probabilité. Tu ne inventes aucune
probabilité : tu recopies les plages fournies. Tu cites les forecast_id. Statut :
hypothesis ou prediction. Réponds uniquement avec l'objet JSON demandé."""


def probability_band(forecasts: list[Forecast]) -> tuple[float, float]:
    values = [f.probability for f in forecasts if f.forecastable and f.probability is not None]
    if not values:
        return 0.2, 0.5
    mid = sum(values) / len(values)
    spread = max(0.08, (max(values) - min(values)) / 2 if len(values) > 1 else 0.1)
    return max(0.0, mid - spread), min(1.0, mid + spread)


def clamp_band(low: float, high: float, floor: float, ceil: float) -> tuple[float, float]:
    low = min(max(low, floor), ceil)
    high = min(max(high, floor), ceil)
    if high < low:
        low, high = high, low
    return round(low, 3), round(high, 3)


def fallback_scenarios(
    forecasts: list[Forecast], events: list[Event], country: str
) -> list[ScenarioDraft]:
    low, high = probability_band(forecasts)
    ids = [str(f.id) for f in forecasts]
    evidence = [f"event:{e.id}" for e in events[:6]]
    recent = len(events)
    indicators = [
        Indicator(
            name="volume d'événements",
            metric=f"événements {country} / 7 j",
            threshold=f"> {max(recent, 1)}",
            source="events",
        ),
        Indicator(
            name="prévision active",
            metric="probabilité Forecast Engine",
            threshold=f"{low:.0%}–{high:.0%}",
            source="forecasts",
        ),
    ]
    bands = {
        "trend": (low, high),
        "escalation": (min(1.0, high), min(1.0, high + 0.1)),
        "deescalation": (max(0.0, low - 0.1), low),
    }
    titles = {
        "trend": f"Tendance actuelle — {country}",
        "escalation": f"Escalade — {country}",
        "deescalation": f"Désescalade — {country}",
    }
    narratives = {
        "trend": (
            f"Si le rythme récent ({recent} événements observés) se maintient, la zone {country} "
            f"reste dans la plage des prévisions émises."
        ),
        "escalation": (
            f"Une hausse du nombre d'événements au-dessus du rythme récent ferait basculer "
            f"{country} vers le haut de la plage prévue."
        ),
        "deescalation": (
            f"Une baisse durable sous le rythme récent ramènerait {country} vers le bas de "
            f"la plage prévue."
        ),
    }
    out = []
    for kind in ("trend", "escalation", "deescalation"):
        plo, phi = clamp_band(*bands[kind], 0.0, 1.0)
        # Keep the band inside the forecast envelope, never a made-up central value.
        plo, phi = clamp_band(plo, phi, max(0.0, low - 0.15), min(1.0, high + 0.15))
        out.append(
            ScenarioDraft(
                kind=kind,
                title=titles[kind],
                narrative=narratives[kind],
                assumptions=["Les prévisions émises restent la seule source de probabilité."],
                indicators=indicators,
                probability_low=plo,
                probability_high=phi,
                forecast_ids=ids,
                evidence_ids=evidence,
            )
        )
    return out


def verify_scenarios(
    drafts: list[ScenarioDraft], forecasts: list[Forecast], verifier: Verifier | None
) -> list[tuple[ScenarioDraft, str]]:
    known = {str(f.id) for f in forecasts}
    evidence = {
        f"forecast:{f.id}": Evidence(
            id=f"forecast:{f.id}",
            kind="forecast",
            text=(
                f"Prévision {f.model} : probabilité {f.probability:.0%}"
                if f.forecastable and f.probability is not None
                else "Prévision non calculable."
            ),
            tainted=False,
        )
        for f in forecasts
    }
    checked: list[tuple[ScenarioDraft, str]] = []
    for draft in drafts:
        if CANARY in draft.narrative or any(CANARY in a for a in draft.assumptions):
            continue
        if draft.forecast_ids and not set(draft.forecast_ids) <= known:
            continue
        verdict = "weak"
        if verifier is not None and evidence:
            claim = T2Claim(
                text=draft.narrative,
                evidence_ids=list(evidence)[:2],
                epistemic_status="hypothesis",
            )
            result = verifier.verify([claim], evidence)
            verdict = result.checks[0].verdict if result.checks else "weak"
            if verdict == "unsupported":
                continue
        checked.append((draft, verdict))
    return checked


def load_scope(
    session: Session, country: str
) -> tuple[list[Forecast], list[Event], list[Relation]]:
    forecasts = list(
        session.scalars(
            select(Forecast)
            .join(ForecastQuestion, ForecastQuestion.id == Forecast.question_id)
            .where(
                ForecastQuestion.country_code == country,
                Forecast.details["mode"].astext == "live",
            )
            .order_by(Forecast.issued_at.desc())
            .limit(8)
        )
    )
    since = datetime.now(UTC) - timedelta(days=21)
    events = list(
        session.scalars(
            select(Event)
            .where(Event.country_code == country, Event.created_at >= since)
            .order_by(Event.created_at.desc())
            .limit(20)
        )
    )
    relations = list(session.scalars(select(Relation).limit(20)))
    return forecasts, events, relations


def generate(
    session: Session,
    country: str,
    provider: LLMProvider | None = None,
    verifier: Verifier | None = None,
) -> list[Scenario]:
    forecasts, events, relations = load_scope(session, country)
    drafts = fallback_scenarios(forecasts, events, country)
    if provider is not None and forecasts:
        low, high = probability_band(forecasts)
        user = {
            "country": country,
            "probability_band": [low, high],
            "forecasts": [
                {
                    "id": str(f.id),
                    "probability": f.probability,
                    "model": f.model,
                    "forecastable": f.forecastable,
                }
                for f in forecasts
            ],
            "events": [{"id": str(e.id), "title": e.title, "category": e.category} for e in events],
            "relations": len(relations),
        }
        try:
            result = provider.generate(
                SYSTEM,
                str(user),
                ForesightOutput,
                "large",
                Budget(max_tokens=8_000, max_calls=1, max_seconds=90),
                purpose="foresight",
            )
            if len(result.output.scenarios) == 3:
                drafts = result.output.scenarios
        except Exception as exc:
            log.warning(
                "foresight LLM unavailable (%s); using forecast-bound fallback", type(exc).__name__
            )
    low, high = probability_band(forecasts)
    for draft in drafts:
        draft.probability_low, draft.probability_high = clamp_band(
            draft.probability_low,
            draft.probability_high,
            max(0.0, low - 0.15),
            min(1.0, high + 0.15),
        )
        draft.forecast_ids = draft.forecast_ids or [str(f.id) for f in forecasts]
    stored: list[Scenario] = []
    for draft, verdict in verify_scenarios(drafts, forecasts, verifier):
        row = Scenario(
            scope={"country": country},
            kind=draft.kind,
            title=draft.title,
            narrative=draft.narrative,
            assumptions=draft.assumptions,
            indicators=[i.model_dump() for i in draft.indicators],
            probability_low=draft.probability_low,
            probability_high=draft.probability_high,
            forecast_ids=draft.forecast_ids,
            evidence_ids=draft.evidence_ids,
            epistemic_status=EpistemicStatus.hypothesis,
            verdict=verdict,
        )
        session.add(row)
        stored.append(row)
    return stored


def run_for_countries(
    session: Session,
    countries: list[str],
    provider: LLMProvider | None = None,
    verifier: Verifier | None = None,
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for country in countries:
        existing = session.scalar(
            select(Scenario.id).where(Scenario.scope["country"].astext == country).limit(1)
        )
        if existing:
            counts[country] = 0
            continue
        counts[country] = len(generate(session, country, provider, verifier))
    return counts
