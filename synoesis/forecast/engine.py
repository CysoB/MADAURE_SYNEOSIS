"""Forecast Engine: configured questions, rolling backtest, immutable issuance, resolution."""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.core.models import Forecast, ForecastQuestion
from synoesis.forecast.data import Series
from synoesis.forecast.models import MODELS, REFERENCES, Pmf, brier, crps, log_loss

log = logging.getLogger(__name__)


class QuestionSpec(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    title: str
    kind: Literal["count_at_least", "above_p90"]
    category: str
    country_code: str = Field(min_length=2, max_length=2)
    horizon_days: int = Field(ge=1, le=90)
    threshold: int | None = Field(default=None, ge=1)
    base_source: Literal["ucdp", "events"]


def load_questions(path: Path) -> list[QuestionSpec]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    specs = [QuestionSpec.model_validate(item) for item in raw]
    for spec in specs:
        if spec.kind == "count_at_least" and spec.threshold is None:
            raise ValueError(f"{spec.id}: count_at_least needs a threshold")
    return specs


def sync_questions(session: Session, specs: list[QuestionSpec]) -> None:
    for spec in specs:
        session.merge(ForecastQuestion(**spec.model_dump(), active=True))


def event_threshold(spec: QuestionSpec, history: list[int]) -> int:
    """Count k such that the forecast event is `Y >= k`."""
    if spec.kind == "count_at_least":
        assert spec.threshold is not None
        return spec.threshold
    ordered = sorted(history)
    p90 = ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))]
    return p90 + 1  # strictly above the 90th percentile


@dataclass
class Prediction:
    model: str
    pmf: Pmf
    k: int

    @property
    def probability(self) -> float:
        return self.pmf.sf(self.k)

    def payload(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "probability": self.probability,
            "expected": self.pmf.mean,
            "interval_low": float(self.pmf.quantile(0.05)),
            "interval_high": float(self.pmf.quantile(0.95)),
            "distribution": {"pmf": [round(p, 6) for p in self.pmf.probs[:400]]},
        }


def predict(
    spec: QuestionSpec, series: Series, until: date, model: str, min_blocks: int
) -> Prediction | None:
    """Distribution of the block that starts the day after `until` (None: not forecastable)."""
    blocks = [count for _, count in series.blocks(spec.horizon_days, until)]
    if len(blocks) < min_blocks:
        return None
    target_mid = until + timedelta(days=spec.horizon_days // 2 + 1)
    season = series.month_factor(target_mid.month, until)
    return Prediction(model, MODELS[model](blocks, season), event_threshold(spec, blocks))


@dataclass
class BacktestResult:
    question_id: str
    n: int
    scores: dict[str, dict[str, float]]  # model -> brier / log_loss / crps (means)
    best: str
    pairs: dict[str, list[tuple[float, int]]] = field(default_factory=dict)  # reliability


def backtest(
    spec: QuestionSpec, series: Series, origins: int, min_blocks: int
) -> BacktestResult | None:
    """Rolling-origin evaluation on the most recent `origins` blocks of the series."""
    blocks = series.blocks(spec.horizon_days)
    if len(blocks) < min_blocks + 3:
        return None
    sums: dict[str, defaultdict[str, float]] = {m: defaultdict(float) for m in MODELS}
    pairs: dict[str, list[tuple[float, int]]] = {m: [] for m in MODELS}
    n = 0
    for index in range(max(min_blocks, len(blocks) - origins), len(blocks)):
        start, observed = blocks[index]
        until = start - timedelta(days=1)
        for name in MODELS:
            pred = predict(spec, series, until, name, min_blocks)
            if pred is None:
                break
            outcome = int(observed >= pred.k)
            p = pred.probability
            sums[name]["brier"] += brier(p, outcome)
            sums[name]["log_loss"] += log_loss(p, outcome)
            sums[name]["crps"] += crps(pred.pmf, observed)
            pairs[name].append((round(p, 4), outcome))
        else:
            n += 1
    if not n:
        return None
    scores = {m: {k: v / n for k, v in s.items()} for m, s in sums.items()}
    best = min(scores, key=lambda m: (scores[m]["brier"], scores[m]["log_loss"]))
    return BacktestResult(spec.id, n, scores, best, pairs)


def _day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=UTC)


def issue(
    session: Session,
    spec: QuestionSpec,
    series: Series,
    result: BacktestResult | None,
    min_blocks: int,
    now: datetime | None = None,
) -> Forecast | None:
    """Issue today's forecast for a question (at most one per question and day). The data may
    stop before today (UCDP releases lag): the forecast then targets the next block after
    today, with a model that does not depend on recent weeks."""
    now = now or datetime.now(UTC)
    today = now.date()
    exists = session.scalar(
        select(func.count())
        .select_from(Forecast)
        .where(
            Forecast.question_id == spec.id,
            Forecast.issued_at >= _day_start(today),
            Forecast.details["mode"].astext == "live",
        )
    )
    if exists:
        return None
    stale_days = (today - series.end).days
    stale = stale_days > spec.horizon_days * 2
    model = "climatology" if stale or result is None else result.best
    pred = predict(spec, series, series.end, model, min_blocks)
    window_start = _day_start(today + timedelta(days=1))
    common: dict[str, Any] = {
        "question_id": spec.id,
        "issued_at": now,
        "window_start": window_start,
        "resolves_at": window_start + timedelta(days=spec.horizon_days),
        "data_version": series.version,
    }
    details: dict[str, Any] = {"mode": "live", "data_end": series.end.isoformat()}
    if result is not None:
        details["backtest"] = {"n": result.n, "best": result.best, "scores": result.scores}
    if stale:
        details["note"] = (
            f"données arrêtées {stale_days} jours avant l'émission : taux de base (climatologie)"
        )
    if pred is None:
        forecast = Forecast(
            **common,
            model="none",
            forecastable=False,
            details={**details, "reason": "historique insuffisant"},
        )
    else:
        payload = pred.payload()
        details["event_threshold"] = pred.k
        forecast = Forecast(**common, **payload, forecastable=True, details=details)
    session.add(forecast)
    return forecast


def store_backtest(
    session: Session, spec: QuestionSpec, series: Series, result: BacktestResult
) -> int:
    """Persist the backtest once per data version (resolved, `mode=backtest`) for the scores
    page and the reliability diagram."""
    already = session.scalar(
        select(func.count())
        .select_from(Forecast)
        .where(
            Forecast.question_id == spec.id,
            Forecast.data_version == series.version,
            Forecast.details["mode"].astext == "backtest",
        )
    )
    if already:
        return 0
    now = datetime.now(UTC)
    for model, scores in result.scores.items():
        session.add(
            Forecast(
                question_id=spec.id,
                issued_at=now,
                window_start=_day_start(series.start),
                resolves_at=_day_start(series.end),
                model=model,
                data_version=series.version,
                forecastable=True,
                details={
                    "mode": "backtest",
                    "n": result.n,
                    "best": result.best,
                    "reference": model in REFERENCES,
                    "pairs": result.pairs[model],
                },
                resolved_at=now,
                scores=scores,
            )
        )
    return len(result.scores)


def resolve_due(
    session: Session, series_for: dict[str, Series], now: datetime | None = None
) -> int:
    """Score live forecasts whose window has ended and whose data covers the window."""
    now = now or datetime.now(UTC)
    due = session.execute(
        select(Forecast, ForecastQuestion)
        .join(ForecastQuestion, ForecastQuestion.id == Forecast.question_id)
        .where(
            Forecast.resolved_at.is_(None),
            Forecast.resolves_at <= now,
            Forecast.forecastable.is_(True),
            Forecast.details["mode"].astext == "live",
        )
    ).all()
    resolved = 0
    for forecast, question in due:
        series = series_for.get(question.id)
        last_day = (forecast.resolves_at - timedelta(days=1)).date()
        if series is None or series.end < last_day:
            continue  # resolution data not available yet (e.g. next UCDP release)
        first = (forecast.window_start.date() - series.start).days
        observed = sum(series.counts[first : first + question.horizon_days])
        k = int(forecast.details.get("event_threshold", question.threshold or 1))
        outcome = int(observed >= k)
        pmf = Pmf(tuple(forecast.distribution.get("pmf", [])) or (1.0,))
        p = forecast.probability or 0.0
        forecast.outcome_count = observed
        forecast.outcome = float(outcome)
        forecast.resolved_at = now
        forecast.scores = {
            "brier": brier(p, outcome),
            "log_loss": log_loss(p, outcome),
            "crps": crps(pmf, observed),
        }
        resolved += 1
    return resolved
