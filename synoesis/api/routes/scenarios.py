"""Foresight scenarios and one-click indicator watch rules."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from synoesis.core.db import session_scope
from synoesis.core.models import Scenario, Watchlist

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
        rules = list(watchlist.rules or [])
        rules.append(
            {
                "kind": "foresight_indicator",
                "scenario_id": str(scenario.id),
                "indicator": indicator,
            }
        )
        watchlist.rules = rules
        return {"watchlist_id": str(watchlist.id), "rules": len(rules)}
