"""Foresight scenarios and one-click indicator watch rules."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from synoesis.core.db import session_scope
from sqlalchemy.orm.attributes import flag_modified

from synoesis.core.geo import centroid
from synoesis.core.models import Alert, Event, Scenario, Watchlist

router = APIRouter(prefix="/scenarios", tags=["scenarios"])


class ScenarioOut(BaseModel):
    id: uuid.UUID
    investigation_id: uuid.UUID | None
    scope: dict[str, Any]
    kind: str
    title: str
    narrative: str
    assumptions: list[str]
    indicators: list[dict[str, Any]]
    probability_low: float | None
    probability_high: float | None
    forecast_ids: list[str]
    evidence_ids: list[str]
    epistemic_status: str
    verdict: str | None
    created_at: datetime


class WatchIndicatorRequest(BaseModel):
    watchlist_id: uuid.UUID
    indicator_index: int = Field(ge=0)


@router.get("")
def list_scenarios(country: str | None = None) -> list[ScenarioOut]:
    query = select(Scenario).order_by(Scenario.created_at.desc())
    with session_scope(readonly=True) as session:
        rows = list(session.scalars(query.limit(100)))
    if country:
        rows = [r for r in rows if (r.scope or {}).get("country") == country.upper()]
    return [ScenarioOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/{scenario_id}/watch")
def watch_indicator(scenario_id: uuid.UUID, body: WatchIndicatorRequest) -> dict[str, Any]:
    with session_scope() as session:
        scenario = session.get(Scenario, scenario_id)
        watchlist = session.get(Watchlist, body.watchlist_id)
        if scenario is None or watchlist is None:
            raise HTTPException(404, "scenario or watchlist not found")
        if body.indicator_index >= len(scenario.indicators or []):
            raise HTTPException(422, "unknown indicator")
        indicator = scenario.indicators[body.indicator_index]
        rules = [
            rule
            for rule in (watchlist.rules or [])
            if not (
                rule.get("kind") == "foresight_indicator"
                and rule.get("scenario_id") == str(scenario.id)
                and rule.get("indicator_index") == body.indicator_index
            )
        ]
        rules.append(
            {
                "kind": "foresight_indicator",
                "scenario_id": str(scenario.id),
                "indicator_index": body.indicator_index,
                "indicator": indicator,
                "probability_low": scenario.probability_low,
                "probability_high": scenario.probability_high,
                "followed_at": datetime.now(__import__("datetime").UTC).isoformat(),
            }
        )
        watchlist.rules = rules
        flag_modified(watchlist, "rules")
        return {"watchlist_id": str(watchlist.id), "rules": len(rules), "followed": True}


@router.get("/followed")
def followed_indicators() -> list[dict[str, Any]]:
    with session_scope(readonly=True) as session:
        watchlists = list(session.scalars(select(Watchlist)))
        scenarios = {row.id: row for row in session.scalars(select(Scenario))}
    out = []
    seen: set[tuple[object, int]] = set()
    for watchlist in watchlists:
        for rule in watchlist.rules or []:
            if rule.get("kind") != "foresight_indicator":
                continue
            marker = (rule.get("scenario_id"), int(rule.get("indicator_index") or 0))
            if marker in seen:
                continue
            seen.add(marker)
            scenario = scenarios.get(__import__("uuid").UUID(rule["scenario_id"])) if rule.get("scenario_id") else None
            index = int(rule.get("indicator_index") or 0)
            current = None
            if scenario and index < len(scenario.indicators or []):
                current = scenario.indicators[index]
            out.append(
                {
                    "watchlist_id": str(watchlist.id),
                    "watchlist": watchlist.name,
                    "scenario_id": rule.get("scenario_id"),
                    "title": scenario.title if scenario else None,
                    "indicator_index": index,
                    "indicator": current or rule.get("indicator"),
                    "probability_low": scenario.probability_low if scenario else rule.get("probability_low"),
                    "probability_high": scenario.probability_high if scenario else rule.get("probability_high"),
                    "changed": bool(
                        scenario
                        and (
                            scenario.probability_low != rule.get("probability_low")
                            or scenario.probability_high != rule.get("probability_high")
                        )
                    ),
                }
            )
    return out


@router.delete("/{scenario_id}/watch")
def unfollow_indicator(scenario_id: uuid.UUID, watchlist_id: uuid.UUID, indicator_index: int = 0) -> dict[str, Any]:
    with session_scope() as session:
        watchlist = session.get(Watchlist, watchlist_id)
        if watchlist is None:
            raise HTTPException(404, "watchlist not found")
        before = list(watchlist.rules or [])
        watchlist.rules = [
            rule
            for rule in before
            if not (
                rule.get("kind") == "foresight_indicator"
                and rule.get("scenario_id") == str(scenario_id)
                and int(rule.get("indicator_index") or 0) == indicator_index
            )
        ]
        flag_modified(watchlist, "rules")
        return {"removed": len(before) - len(watchlist.rules)}


@router.post("/followed/check")
def check_followed() -> dict[str, Any]:
    """Create an alert when a followed scenario probability band has changed."""
    created = 0
    with session_scope() as session:
        watchlists = list(session.scalars(select(Watchlist)))
        for watchlist in watchlists:
            for rule in watchlist.rules or []:
                if rule.get("kind") != "foresight_indicator" or not rule.get("scenario_id"):
                    continue
                scenario = session.get(Scenario, uuid.UUID(rule["scenario_id"]))
                if scenario is None:
                    continue
                if scenario.probability_low == rule.get("probability_low") and scenario.probability_high == rule.get(
                    "probability_high"
                ):
                    continue
                session.add(
                    Alert(
                        watchlist_id=watchlist.id,
                        rule="followed_indicator",
                        severity="moderate",
                        dedup_key=f"follow:{scenario.id}:{rule.get('indicator_index')}:{scenario.probability_low}",
                        group_key=f"scenario:{scenario.id}",
                        title=f"Indicateur suivi modifié : {scenario.title}",
                        body="La fourchette de probabilité du scénario a changé depuis le suivi.",
                        payload={"scenario_id": str(scenario.id), "reason": "changement de probabilité"},
                        status="new",
                    )
                )
                rule["probability_low"] = scenario.probability_low
                rule["probability_high"] = scenario.probability_high
                created += 1
            flag_modified(watchlist, "rules")
    return {"alerts": created}


@router.get("/map")
def scenario_map() -> dict[str, Any]:
    """Zones named by stored scenarios. Exposure stays a hypothesis."""
    with session_scope(readonly=True) as session:
        rows = list(session.scalars(select(Scenario).order_by(Scenario.created_at.desc()).limit(40)))
        events = {
            str(row.id): row
            for row in session.scalars(select(Event).limit(400))
        }
    zones = []
    arcs = []
    for scenario in rows:
        country = (scenario.scope or {}).get("country")
        point = centroid(country) if country else None
        if point is None:
            continue
        zones.append(
            {
                "scenario_id": str(scenario.id),
                "title": scenario.title,
                "kind": scenario.kind,
                "country": country,
                "lat": point[0],
                "lon": point[1],
                "exposure": "hypothesis",
                "role": "direct",
                "probability_low": scenario.probability_low,
                "probability_high": scenario.probability_high,
                "horizon": None,
                "evidence_ids": scenario.evidence_ids or [],
            }
        )
        others = []
        for evidence_id in scenario.evidence_ids or []:
            event = events.get(str(evidence_id).removeprefix("event:"))
            if event and event.country_code and event.country_code != country:
                others.append(event.country_code)
        for other in sorted(set(others)):
            dest = centroid(other)
            if dest is None:
                continue
            zones.append(
                {
                    "scenario_id": str(scenario.id),
                    "title": scenario.title,
                    "kind": scenario.kind,
                    "country": other,
                    "lat": dest[0],
                    "lon": dest[1],
                    "exposure": "hypothesis",
                    "role": "indirect",
                    "probability_low": scenario.probability_low,
                    "probability_high": scenario.probability_high,
                    "evidence_ids": scenario.evidence_ids or [],
                }
            )
            arcs.append(
                {
                    "source": [point[1], point[0]],
                    "target": [dest[1], dest[0]],
                    "weight": 1,
                    "scenario_id": str(scenario.id),
                }
            )
    return {
        "note": "Une zone n'est affichée que si le scénario ou une preuve collectée la nomme. L'exposition reste une hypothèse.",
        "zones": zones,
        "arcs": arcs,
    }
