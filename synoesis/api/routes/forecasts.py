"""Forecast questions, live forecasts, resolved history, scores and reliability."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from synoesis.agents.foresight import forecast_pmf, forecast_threshold, kind_shares
from synoesis.analysis.estimative import term
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import EvalRun, ExternalForecast, Forecast, ForecastQuestion
from synoesis.core.storage import MinioObjectStore
from synoesis.forecast.external import PROVIDER, now_month, views_resolutions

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
    # Whole issued distribution of the number of events: index = count. Empty when none.
    pmf: list[float] = []
    threshold: int | None = None
    # Exclusive parts of that distribution; null when it cannot be split.
    shares: dict[str, float] | None = None


class ViewsMonth(BaseModel):
    month: date
    probability: float | None
    term: str | None
    expected_fatalities: float | None


class Resolution(BaseModel):
    label: str
    probability: float | None
    outcome: int
    brier: float


class CountryComparison(BaseModel):
    """Two systems, two different questions, side by side. Nothing is merged."""

    country_code: str
    synoesis: list[ForecastOut]
    synoesis_titles: dict[str, str]
    views: list[ViewsMonth]
    views_run: str | None
    views_definition: str | None
    views_source: str | None
    synoesis_resolved: list[Resolution]
    views_resolved: list[Resolution]
    # Mean Brier of SYNOESIS minus mean Brier of VIEWS; null until both have resolutions.
    brier_gap: float | None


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
    out = ForecastOut.model_validate(row, from_attributes=True)
    out.pmf, out.threshold = forecast_pmf(row), forecast_threshold(row)
    if out.forecastable and out.pmf and out.threshold is not None:
        out.shares = kind_shares(out.pmf, out.threshold)
    return out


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


@router.get("/comparison")
def compare_with_views(country: str | None = None) -> list[CountryComparison]:
    """SYNOESIS and VIEWS for each followed country, with their resolved questions."""
    store = MinioObjectStore(get_settings())
    with session_scope(readonly=True) as session:
        questions = {q.id: q for q in session.scalars(select(ForecastQuestion))}
        live = session.scalars(
            select(Forecast)
            .where(Forecast.details["mode"].astext == "live")
            .order_by(Forecast.issued_at.desc())
        ).all()
        external = session.scalars(
            select(ExternalForecast)
            .where(
                ExternalForecast.provider == PROVIDER,
                ExternalForecast.target_month >= now_month(),
            )
            .order_by(ExternalForecast.run_id.desc(), ExternalForecast.target_month)
        ).all()
        codes = sorted({q.country_code for q in questions.values()})
        out = []
        for code in [c for c in codes if country is None or c == country.upper()]:
            latest: dict[str, Forecast] = {}
            resolved = []
            for row in live:
                question = questions.get(row.question_id)
                if question is None or question.country_code != code:
                    continue
                latest.setdefault(row.question_id, row)
                if row.resolved_at and row.outcome is not None and row.scores:
                    resolved.append(
                        Resolution(
                            label=f"{question.title} ({row.issued_at.date()})",
                            probability=row.probability,
                            outcome=int(row.outcome),
                            brier=row.scores["brier"],
                        )
                    )
            rows = [e for e in external if e.country_code == code]
            run = rows[0].run_id if rows else None
            rows = [e for e in rows if e.run_id == run]
            views_done = [
                Resolution(
                    label=f"{r['month']:%Y-%m}, {r['deaths']} mort(s)",
                    probability=r["probability"],
                    outcome=r["outcome"],
                    brier=r["brier"],
                )
                for r in views_resolutions(session, store, code)
            ]
            gap = None
            if resolved and views_done:
                gap = round(
                    sum(r.brier for r in resolved) / len(resolved)
                    - sum(r.brier for r in views_done) / len(views_done),
                    4,
                )
            out.append(
                CountryComparison(
                    country_code=code,
                    synoesis=[_forecast_out(f) for f in latest.values()],
                    synoesis_titles={i: questions[i].title for i in latest},
                    views=[
                        ViewsMonth(
                            month=e.target_month,
                            probability=e.probability,
                            term=None if e.probability is None else term(e.probability),
                            expected_fatalities=e.expected_fatalities,
                        )
                        for e in rows
                    ],
                    views_run=run,
                    views_definition=rows[0].definition if rows else None,
                    views_source=rows[0].source_url if rows else None,
                    synoesis_resolved=resolved,
                    views_resolved=views_done,
                    brier_gap=gap,
                )
            )
    return out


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


class MonthlyForecast(BaseModel):
    month: date
    probability: float | None
    term: str | None
    expected: float | None
    interval: list[float] | None
    calibrated: bool = Field(description="The interval held 85 to 95 % of the past months")
    model: str | None


class MonthlyScore(BaseModel):
    """Forecasts whose month is over and covered by UCDP."""

    resolved: int
    brier: float | None
    crps: float | None


class BacktestCell(BaseModel):
    horizon: int
    n: int
    base_rate: float
    coverage_90: float | None = Field(description="Of the model issued for this horizon")
    issued: bool
    scores: dict[str, dict[str, float]]


class MonthlyCountry(BaseModel):
    country_code: str
    synoesis: list[MonthlyForecast]
    views: list[MonthlyForecast]
    synoesis_score: MonthlyScore
    views_score: MonthlyScore
    backtest: list[BacktestCell]


class ReliabilityBin(BaseModel):
    horizon: int
    predicted: float
    observed: float
    n: int


class MonthlyReport(BaseModel):
    definition: str
    run: str | None
    scored_from: int | None
    shape_finder: str | None
    overall: dict[str, dict[str, float]]
    countries: list[MonthlyCountry]
    reliability: list[ReliabilityBin]


def _month(row: ExternalForecast) -> MonthlyForecast:
    detail = row.detail or {}
    return MonthlyForecast(
        month=row.target_month, probability=row.probability, expected=row.expected_fatalities,
        term=None if row.probability is None else term(row.probability),
        interval=detail.get("interval"), model=detail.get("model"),
        calibrated=bool(detail.get("calibrated")),
    )  # fmt: skip


def _mean_scores(rows: list[dict[str, Any]]) -> MonthlyScore:
    def mean(name: str) -> float | None:
        values = [r[name] for r in rows if r.get(name) is not None]
        return round(sum(values) / len(values), 4) if values else None

    return MonthlyScore(resolved=len(rows), brier=mean("brier"), crps=mean("crps"))


def _bins(pairs: dict[str, list[list[float]]], count: int = 10) -> list[ReliabilityBin]:
    out: list[ReliabilityBin] = []
    for horizon, rows in sorted(pairs.items()):
        ordered = sorted(rows)
        size = max(1, len(ordered) // count)
        for start in range(0, len(ordered), size):
            part = ordered[start : start + size]
            if len(part) < size / 2 and out:
                continue
            out.append(
                ReliabilityBin(
                    horizon=int(horizon), n=len(part),
                    predicted=round(sum(p for p, _ in part) / len(part), 4),
                    observed=round(sum(y for _, y in part) / len(part), 4),
                )
            )  # fmt: skip
    return out


def _coverage(found: float | dict[str, float | None] | None, ensemble: bool) -> float | None:
    if isinstance(found, dict):  # since v0.7, one figure per model that can be issued
        return found.get("ensemble" if ensemble else "climatology")
    return found


@router.get("/monthly")
def monthly_forecasts() -> MonthlyReport:
    """At least 25 deaths in the month: SYNOESIS and VIEWS on the same question, their scores
    once the month is known, and the chronological backtest of ours."""
    from synoesis.forecast.monthly import DEFINITION
    from synoesis.forecast.monthly import PROVIDER as OURS

    store = MinioObjectStore(get_settings())
    with session_scope(readonly=True) as session:
        run = session.scalars(
            select(EvalRun)
            .where(EvalRun.suite == "monthly-forecast")
            .order_by(EvalRun.at.desc())
            .limit(1)
        ).first()
        metrics: dict[str, Any] = run.metrics if run else {}
        latest: dict[tuple[str, str, date], ExternalForecast] = {}
        for row in session.scalars(
            select(ExternalForecast)
            .where(ExternalForecast.target_month >= now_month())
            .order_by(ExternalForecast.run_id)
        ):
            latest[(row.provider, row.country_code, row.target_month)] = row
        codes = sorted({code for _, code, _ in latest} | set(metrics.get("countries", {})))
        countries = []
        for code in codes:
            shown = {
                who: [_month(r) for (p, c, _), r in sorted(latest.items()) if (p, c) == (who, code)]
                for who in (OURS, PROVIDER)
            }
            issued_h = {
                (r.detail or {}).get("horizon")
                for (p, c, _), r in latest.items()
                if (p, c) == (OURS, code) and (r.detail or {}).get("model") != "climatology"
            }
            countries.append(
                MonthlyCountry(
                    country_code=code, synoesis=shown[OURS], views=shown[PROVIDER],
                    synoesis_score=_mean_scores(views_resolutions(session, store, code, OURS)),
                    views_score=_mean_scores(views_resolutions(session, store, code)),
                    backtest=[
                        BacktestCell(
                            horizon=int(h), n=cell["n"], base_rate=cell["base_rate"],
                            coverage_90=_coverage(cell["coverage_90"], int(h) in issued_h),
                            scores=cell["scores"],
                            issued=int(h) in issued_h,
                        )
                        for h, cell in sorted(metrics.get("countries", {}).get(code, {}).items())
                    ],
                )
            )  # fmt: skip
    return MonthlyReport(
        definition=DEFINITION, run=metrics.get("run"), scored_from=metrics.get("scored_from"),
        shape_finder=metrics.get("shape_finder"), overall=metrics.get("overall", {}),
        countries=countries, reliability=_bins(metrics.get("reliability", {})),
    )  # fmt: skip
