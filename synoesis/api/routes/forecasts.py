"""Forecast questions, live forecasts, resolved history, scores and reliability."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import select

from synoesis.core.db import session_scope
from synoesis.core.models import Forecast, ForecastQuestion

router = APIRouter(prefix="/forecasts", tags=["forecasts"])


class QuestionOut(BaseModel):
    id: str
    title: str
    kind: str
    category: str
    country_code: str
    horizon_days: int
    threshold: int | None
    base_source: str
    active: bool


class ForecastOut(BaseModel):
    id: uuid.UUID
    question_id: str
    issued_at: datetime
    window_start: datetime
    resolves_at: datetime
    model: str
    data_version: str
    forecastable: bool
    probability: float | None
    expected: float | None
    interval_low: float | None
    interval_high: float | None
    details: dict[str, Any]
    outcome_count: int | None
    outcome: float | None
    resolved_at: datetime | None
    scores: dict[str, Any] | None


class ScoreRow(BaseModel):
    question_id: str
    model: str
    brier: float | None
    log_loss: float | None
    crps: float | None
    n: int | None
    reference: bool


class ReliabilityPoint(BaseModel):
    model: str
    predicted: float
    outcome: int


def _forecast_out(row: Forecast) -> ForecastOut:
    return ForecastOut.model_validate(row, from_attributes=True)


@router.get("/questions")
def list_questions() -> list[QuestionOut]:
    with session_scope(readonly=True) as session:
        rows = session.scalars(select(ForecastQuestion).order_by(ForecastQuestion.id)).all()
        return [QuestionOut.model_validate(r, from_attributes=True) for r in rows]


@router.get("")
def list_forecasts(
    mode: str = Query("live", pattern="^(live|backtest|all)$"),
    question_id: str | None = None,
    resolved: bool | None = None,
) -> list[ForecastOut]:
    query = select(Forecast).order_by(Forecast.issued_at.desc())
    if mode != "all":
        query = query.where(Forecast.details["mode"].astext == mode)
    if question_id:
        query = query.where(Forecast.question_id == question_id)
    if resolved is True:
        query = query.where(Forecast.resolved_at.is_not(None))
    elif resolved is False:
        query = query.where(Forecast.resolved_at.is_(None))
    with session_scope(readonly=True) as session:
        return [_forecast_out(r) for r in session.scalars(query.limit(200))]


@router.get("/scores")
def forecast_scores() -> list[ScoreRow]:
    with session_scope(readonly=True) as session:
        rows = session.scalars(
            select(Forecast).where(Forecast.details["mode"].astext == "backtest")
        ).all()
    out: list[ScoreRow] = []
    for row in rows:
        scores = row.scores or {}
        details = row.details or {}
        out.append(
            ScoreRow(
                question_id=row.question_id,
                model=row.model,
                brier=scores.get("brier"),
                log_loss=scores.get("log_loss"),
                crps=scores.get("crps"),
                n=details.get("n"),
                reference=bool(details.get("reference")),
            )
        )
    return out


@router.get("/reliability")
def reliability_diagram(model: str | None = None) -> list[ReliabilityPoint]:
    query = select(Forecast).where(Forecast.details["mode"].astext == "backtest")
    if model:
        query = query.where(Forecast.model == model)
    points: list[ReliabilityPoint] = []
    with session_scope(readonly=True) as session:
        for row in session.scalars(query):
            for pair in (row.details or {}).get("pairs") or []:
                if isinstance(pair, (list, tuple)) and len(pair) == 2:
                    points.append(
                        ReliabilityPoint(
                            model=row.model, predicted=float(pair[0]), outcome=int(pair[1])
                        )
                    )
    return points
