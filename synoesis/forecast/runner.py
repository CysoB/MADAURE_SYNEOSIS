"""One forecasting cycle: sync questions, backtest, issue today's forecasts, resolve due ones."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.storage import MinioObjectStore, ObjectStore
from synoesis.forecast.data import Series, events_series, ucdp_key, ucdp_series
from synoesis.forecast.engine import (
    backtest,
    issue,
    load_questions,
    resolve_due,
    store_backtest,
    sync_questions,
)

log = logging.getLogger(__name__)


@dataclass
class CycleStats:
    questions: int = 0
    backtested: int = 0
    issued: int = 0
    unforecastable: int = 0
    resolved: int = 0
    best_models: dict[str, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)


def run_cycle(settings: Settings, store: ObjectStore | None = None) -> CycleStats:
    store = store or MinioObjectStore(settings)
    specs = load_questions(settings.forecast_config)
    stats = CycleStats(questions=len(specs))
    has_ucdp = ucdp_key(store) is not None
    min_blocks = settings.forecast_min_history_weeks
    series_for: dict[str, Series] = {}
    with session_scope() as session:
        sync_questions(session, specs)
        for spec in specs:
            if spec.base_source == "ucdp":
                if not has_ucdp:
                    stats.skipped.append(
                        f"{spec.id}: UCDP not loaded (synoesis forecast load-ucdp)"
                    )
                    continue
                series = ucdp_series(store, spec.country_code)
            else:
                series = events_series(session, spec.country_code, spec.category)
            series_for[spec.id] = series
            # 7-day questions: one year of weekly origins; longer horizons: two years.
            origins = 52 if spec.horizon_days <= 7 else max(12, 730 // spec.horizon_days)
            result = backtest(spec, series, origins, min_blocks)
            if result is not None:
                stats.backtested += 1
                stats.best_models[spec.id] = result.best
                store_backtest(session, spec, series, result)
            forecast = issue(session, spec, series, result, min_blocks)
            if forecast is not None:
                stats.issued += 1
                stats.unforecastable += int(not forecast.forecastable)
        stats.resolved = resolve_due(session, series_for)
    return stats
