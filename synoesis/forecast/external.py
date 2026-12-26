"""Reference forecasts of VIEWS (Uppsala, PRIO), kept in their own table and never merged.

The two systems do not predict the same thing: VIEWS gives the probability of at least 25
battle-related deaths in a calendar month, SYNOESIS the probability of a number of events
in a few days. They are therefore compared on their own resolved questions (Brier score),
never by subtracting one probability from the other."""

from __future__ import annotations

import io
import logging
import re
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pyarrow.parquet as pq
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import ExternalForecast
from synoesis.core.storage import ObjectStore
from synoesis.forecast.data import UCDP_COUNTRIES, ucdp_key
from synoesis.forecast.models import crps, negative_binomial

log = logging.getLogger(__name__)
PROVIDER = "views"
DEATHS = 25
DEFINITION = (
    "Probabilité d'au moins 25 morts liées aux combats (conflit impliquant un État) dans le "
    "pays pendant le mois."
)
SOURCE_URL = "https://viewsforecasting.org"


def pick_runs(runs: list[str], model: str, count: int = 1) -> list[str]:
    """Latest production runs of a model, e.g. fatalities003_2026_11_t01."""
    pattern = re.compile(rf"^{re.escape(model)}_\d{{4}}_\d{{2}}_t\d+$")
    return sorted((r for r in runs if pattern.match(r)), reverse=True)[:count]


def parse_rows(payload: dict[str, Any], field: str) -> dict[tuple[str, date], float]:
    out = {}
    for row in payload.get("data") or []:
        if row.get(field) is not None:
            out[(row["isoab"], date(int(row["year"]), int(row["month"]), 1))] = float(row[field])
    return out


def fetch_run(client: Any, settings: Settings, run: str) -> list[dict[str, Any]]:
    iso = {iso3: iso2 for iso2, (iso3, _) in UCDP_COUNTRIES.items()}
    base = f"{settings.views_api_url.rstrip('/')}/{run}/cm/sb"
    query = "&".join(f"iso={code}" for code in iso)
    size = len(iso) * settings.views_months
    values = {}
    for field in ("main_mean", "main_dich"):
        response = client.get(f"{base}/{field}?{query}&pagesize={size}")
        response.raise_for_status()
        values[field] = parse_rows(response.json(), field)
    return [
        {
            "provider": PROVIDER,
            "run_id": run,
            "country_code": iso[iso3],
            "target_month": month,
            "expected_fatalities": values["main_mean"].get((iso3, month)),
            "probability": values["main_dich"].get((iso3, month)),
            "definition": DEFINITION,
            "source_url": SOURCE_URL,
        }
        for iso3, month in sorted(set(values["main_mean"]) | set(values["main_dich"]))
        if iso3 in iso
    ]


def collect_views(settings: Settings, client: Any, runs_wanted: int = 3) -> dict[str, int]:
    """Latest run, plus the previous ones whose months may already be resolved."""
    response = client.get(settings.views_api_url.rstrip("/") + "/")
    response.raise_for_status()
    runs = pick_runs(response.json().get("runs") or [], settings.views_model, runs_wanted)
    if not runs:
        raise RuntimeError(f"no {settings.views_model} run published by VIEWS")
    with session_scope(readonly=True) as session:
        known = set(session.scalars(select(ExternalForecast.run_id).distinct()))
    stored = 0
    for run in runs:
        if run in known:
            continue
        rows = fetch_run(client, settings, run)
        if rows:
            with session_scope() as session:
                session.execute(insert(ExternalForecast).values(rows).on_conflict_do_nothing())
            stored += len(rows)
    return {"points": stored, "anomalies": 0}


def monthly_deaths(store: ObjectStore) -> tuple[dict[tuple[str, date], int], date | None]:
    """State-based deaths per country and month (UCDP), and the last covered day."""
    # The monthly panel follows the candidate releases; the older file may be months behind.
    from synoesis.forecast.panel import load_panel, month_date, panel_key

    if newest := panel_key(store):
        panel = load_panel(store, newest)
        found = {
            (code, month_date(m)): int(panel.deaths[panel.row(code), m])
            for code in UCDP_COUNTRIES
            if code in panel.countries
            for m in range(max(0, panel.last - 23), panel.last + 1)
        }
        return found, month_date(panel.last + 1) - timedelta(days=1)
    key = ucdp_key(store)
    if key is None:
        return {}, None
    table = pq.read_table(
        io.BytesIO(store.get(key)), columns=["iso3", "date_start", "type_of_violence", "best"]
    ).to_pydict()
    iso2 = {iso3: code for code, (iso3, _) in UCDP_COUNTRIES.items()}
    deaths: dict[tuple[str, date], int] = defaultdict(int)
    last = date.min
    rows = zip(*(table[c] for c in ("iso3", "date_start", "type_of_violence", "best")), strict=True)
    for iso3, start, kind, best in rows:
        day = date.fromisoformat(start)
        last = max(last, day)
        if kind == 1:
            deaths[(iso2.get(iso3, iso3), day.replace(day=1))] += best
    return dict(deaths), last


def views_resolutions(
    session: Session, store: ObjectStore, country: str, provider: str = PROVIDER
) -> list[dict[str, Any]]:
    """VIEWS forecasts whose month is entirely covered by UCDP, with their Brier score.
    Only the first month ahead of each run is scored (one forecast per month)."""
    deaths, last = monthly_deaths(store)
    if last is None:
        return []
    rows = session.scalars(
        select(ExternalForecast)
        .where(
            ExternalForecast.provider == provider,
            ExternalForecast.country_code == country,
            ExternalForecast.probability.is_not(None),
        )
        .order_by(ExternalForecast.target_month, ExternalForecast.run_id)
    ).all()
    latest: dict[date, ExternalForecast] = {}
    for row in rows:
        latest[row.target_month] = row  # the most recent run that forecast this month
    out = []
    for month, row in latest.items():
        following = date(month.year + month.month // 12, month.month % 12 + 1, 1)
        if (following - last).days > 3:  # the release does not cover the whole month
            continue
        observed = deaths.get((country, month), 0)
        outcome = int(observed >= DEATHS)
        out.append(
            {
                "month": month,
                "run_id": row.run_id,
                "probability": row.probability,
                "deaths": observed,
                "outcome": outcome,
                "brier": round(((row.probability or 0.0) - outcome) ** 2, 4),
                "crps": _crps(row.expected_fatalities, observed),
            }
        )
    return out


def _crps(expected: float | None, observed: int) -> float | None:
    """Of the distribution both systems get from their expected deaths: VIEWS publishes a mean,
    so the comparison puts the same dispersion around both."""
    if expected is None:
        return None
    return round(crps(negative_binomial(min(expected, 1500.0), 0.5), min(observed, 1500)), 2)


def now_month() -> date:
    return datetime.now(UTC).date().replace(day=1)
