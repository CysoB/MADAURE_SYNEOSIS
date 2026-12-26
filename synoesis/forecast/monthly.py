"""Monthly forecast: probability of at least 25 deaths in a conflict involving a state, per
country, one to three months ahead. Same event as VIEWS, so that both are scored alike.

Strictly chronological: a forecast made at the end of month t only uses what happened up to t,
the models are refitted each January, and the calibration, the weights and the intervals of a
year come from the forecasts of earlier years. A country only gets a machine-learning forecast
where the backtest beats its climatology on both scores."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from synoesis.forecast.models import MODELS, Pmf, brier, climatology, crps, negative_binomial
from synoesis.forecast.panel import FIRST_YEAR, Panel

VERSION = "ged-month-v2"  # v2: adaptive intervals
THRESHOLD = 25
HORIZONS = (1, 2, 3)
WARM_UP = 24  # months of history before the first training row
FIRST_FORECAST = 2008  # first year forecast out of sample
FIRST_SCORED = 2014  # the years before only serve the calibration and the weights
ML, SHAPES = "lightgbm_tweedie", "shape_finder"
CAP = 1500.0
LAGS = (0, 1, 2, 3, 5, 11)
WINDOWS = (3, 6, 12, 24)
FEATURES = (
    *(f"deaths_lag{x}" for x in LAGS), *(f"deaths_mean{w}" for w in WINDOWS),
    *(f"events_mean{w}" for w in WINDOWS), "other_mean6", "neighbours_mean3", "neighbours_mean12",
    "since_25", "since_any", "peak_24", "month_sin", "month_cos", "share_months_25",
)  # fmt: skip


def features(panel: Panel) -> np.ndarray:
    """[country, month, feature], each computed from the months up to and including `month`."""
    dead, events = np.log1p(panel.deaths), np.log1p(panel.events)
    n, months = dead.shape

    def lag(x: np.ndarray, k: int) -> np.ndarray:
        out = np.zeros_like(x)
        out[:, k:] = x[:, : months - k]
        return out

    def rolling(x: np.ndarray, w: int) -> np.ndarray:
        total = np.concatenate([np.zeros((n, 1)), np.cumsum(x, axis=1)], axis=1)
        start = np.maximum(np.arange(months) + 1 - w, 0)
        return (total[:, 1:] - total[:, start]) / (np.arange(months) + 1 - start)

    def since(hit: np.ndarray) -> np.ndarray:
        out, last = np.zeros((n, months)), np.full(n, -60.0)
        for m in range(months):
            last = np.where(hit[:, m], m, last)
            out[:, m] = np.minimum(m - last, 60)
        return out

    near = dead[panel.neighbours].mean(axis=1)
    peak = np.stack([lag(dead, k) for k in range(24)]).max(axis=0)
    calendar = np.arange(months) % 12 * 2 * np.pi / 12
    columns = [
        *(lag(dead, k) for k in LAGS), *(rolling(dead, w) for w in WINDOWS),
        *(rolling(events, w) for w in WINDOWS), rolling(np.log1p(panel.other), 6),
        rolling(near, 3), rolling(near, 12), since(panel.deaths >= THRESHOLD),
        since(panel.deaths > 0), peak, np.tile(np.sin(calendar), (n, 1)),
        np.tile(np.cos(calendar), (n, 1)),
        rolling((panel.deaths >= THRESHOLD).astype(float), 60),
    ]  # fmt: skip
    return np.stack(columns, axis=2)


def _fit(x: np.ndarray, y: np.ndarray) -> Any:
    import lightgbm as lgb

    parameters = {
        "objective": "tweedie", "tweedie_variance_power": 1.5, "learning_rate": 0.05,
        "num_leaves": 15, "min_data_in_leaf": 60, "feature_fraction": 0.8, "lambda_l2": 5.0,
        "verbosity": -1, "num_threads": 4, "seed": 7, "deterministic": True, "force_row_wise": True,
    }  # fmt: skip
    return lgb.train(parameters, lgb.Dataset(x, np.minimum(y, CAP)), num_boost_round=160)


def machine_means(panel: Panel, first_year: int = FIRST_FORECAST) -> np.ndarray:
    """[country, origin month, horizon]: expected deaths, NaN before the first forecast. The
    model of a year is trained on the targets known before that year begins."""
    x = features(panel)
    n, months, _ = x.shape
    out = np.full((n, months, len(HORIZONS)), np.nan)
    for slot, h in enumerate(HORIZONS):
        for year in range(first_year, FIRST_YEAR + (months - 1) // 12 + 1):
            start = (year - FIRST_YEAR) * 12 - 1  # origin: the last month of the year before
            stop = min(start + 12, months)
            origins = np.arange(WARM_UP, start - h + 1)  # their target month is <= start
            model = _fit(
                x[:, origins].reshape(-1, x.shape[2]), panel.deaths[:, origins + h].reshape(-1)
            )
            block = x[:, start:stop]
            out[:, start:stop, slot] = model.predict(block.reshape(-1, x.shape[2])).reshape(n, -1)
    return out


def shape_means(
    panel: Panel, rows: Sequence[int], origins: Sequence[int], window: int = 10, keep: int = 30
) -> np.ndarray:
    """Shape Finder: the past windows of any country whose curve looks most like the recent one
    (dynamic time warping), and what followed them. [country,
    origin, horizon], NaN where it was not asked"""
    dead = panel.deaths
    n, months = dead.shape
    views = np.lib.stride_tricks.sliding_window_view(dead, window, axis=1)  # [c, start, window]
    top = views.max(axis=2)
    horizon = max(HORIZONS)
    usable = np.zeros(top.shape, bool)
    usable[:, : months - window - horizon + 1] = True
    usable &= top >= 5
    country, start = np.nonzero(usable)
    ends = start + window - 1
    curves = (views[country, start] / top[country, start][:, None]).astype(np.float32)
    after = np.stack([dead[country, ends + h] for h in HORIZONS], axis=1)
    after = after / top[country, start][:, None]
    out = np.full((n, months, len(HORIZONS)), np.nan)
    for row in rows:
        for origin in origins:
            out[row, origin] = 0.0
            recent = dead[row, origin - window + 1 : origin + 1]
            scale = recent.max()
            if scale < 1:
                continue
            known = ends + horizon <= origin  # what followed is known at the origin
            distance = _dtw(curves[known], (recent / scale).astype(np.float32))
            best = np.argpartition(distance, min(keep, len(distance) - 1))[:keep]
            out[row, origin] = np.minimum(after[known][best], 5).mean(axis=0) * scale
    return out


def _dtw(curves: np.ndarray, target: np.ndarray, band: int = 2) -> np.ndarray:
    size = len(target)
    cost = np.full((size + 1, size + 1, len(curves)), np.inf, np.float32)
    cost[0, 0] = 0
    for a in range(1, size + 1):
        for b in range(max(1, a - band), min(size, a + band) + 1):
            step = np.minimum(np.minimum(cost[a - 1, b], cost[a, b - 1]), cost[a - 1, b - 1])
            cost[a, b] = step + (curves[:, a - 1] - target[b - 1]) ** 2
    return cost[size, size]


def isotonic(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Pool adjacent violators: the increasing step function closest to the outcomes."""
    order = np.argsort(x, kind="stable")
    blocks: list[list[float]] = []
    for value, outcome in zip(x[order], y[order], strict=True):
        blocks.append([float(outcome), 1.0, float(value)])
        while len(blocks) > 1 and blocks[-2][0] >= blocks[-1][0]:
            mean, weight, top = blocks.pop()
            total = blocks[-1][1] + weight
            blocks[-1] = [(blocks[-1][0] * blocks[-1][1] + mean * weight) / total, total, top]
    return np.array([b[2] for b in blocks]), np.array([b[0] for b in blocks])


def calibrated(curve: tuple[np.ndarray, np.ndarray], x: float) -> float:
    """Never 0 or 1: the past is finite."""
    return float(np.clip(np.interp(x, *curve), 0.005, 0.995))


@dataclass
class Member:
    pmf: Pmf
    probability: float


def _size(means: np.ndarray, observed: np.ndarray) -> float:
    """Dispersion of a negative binomial with these means (method of moments)."""
    excess = float(((observed - means) ** 2 - means).sum())
    return float(np.clip((means**2).sum() / max(excess, 1e-9), 0.05, 20.0))


class MeanModel:
    """A model that gives a mean: its distribution and its calibrated probability come from the
    errors it made, on every country it covers, before the origin."""

    def __init__(self, panel: Panel, means: np.ndarray) -> None:
        self.panel, self.means = panel, means
        self._learned: dict[tuple[int, int], tuple[float, tuple[np.ndarray, np.ndarray]]] = {}

    def _learn(self, origin: int, slot: int) -> tuple[float, tuple[np.ndarray, np.ndarray]]:
        if (origin, slot) not in self._learned:
            h = HORIZONS[slot]
            past = np.arange((FIRST_FORECAST - FIRST_YEAR) * 12 - 1, origin - h + 1)
            guess = self.means[:, past, slot].reshape(-1)
            seen = np.minimum(self.panel.deaths[:, past + h].reshape(-1), CAP)
            made = ~np.isnan(guess)
            guess, seen = guess[made], seen[made]
            active = guess > 0.5
            size = _size(guess[active], seen[active]) if active.sum() > 50 else 0.3
            curve = isotonic(np.log1p(guess), (seen >= THRESHOLD).astype(float))
            self._learned[(origin, slot)] = size, curve
        return self._learned[(origin, slot)]

    def member(self, row: int, origin: int, slot: int) -> Member:
        size, curve = self._learn(origin, slot)
        mean = float(self.means[row, origin, slot])
        pmf = negative_binomial(min(mean, CAP), size)
        return Member(pmf, calibrated(curve, float(np.log1p(mean))))


def members(
    panel: Panel, machine: MeanModel, shapes: MeanModel | None, row: int, origin: int, slot: int
) -> dict[str, Member]:
    history = [int(min(v, CAP)) for v in panel.deaths[row, : origin + 1]]
    target = (origin + HORIZONS[slot]) % 12
    same = [v for m, v in enumerate(history) if m % 12 == target]
    overall = sum(history) / len(history)
    season = (
        float(np.clip(0.5 + 0.5 * (sum(same) / len(same)) / overall, 0.5, 2)) if overall else 1.0
    )
    out = {}
    for name, model in MODELS.items():
        pmf = model(history, season)
        out[name] = Member(pmf, pmf.sf(THRESHOLD))
    out[ML] = machine.member(row, origin, slot)
    if shapes is not None:
        out[SHAPES] = shapes.member(row, origin, slot)
    return out


def weights(
    history: Sequence[tuple[dict[str, Member], int]], names: Sequence[str]
) -> dict[str, float]:
    """Better past Brier, more weight. Equal weights until enough forecasts are scored."""
    if len(history) < 24:
        return {n: 1 / len(names) for n in names}
    past = {
        n: float(np.mean([brier(m[n].probability, int(y >= THRESHOLD)) for m, y in history]))
        for n in names
    }
    best = min(past.values())
    raw = {n: float(np.exp(-(v - best) / max(0.1 * best, 1e-3))) for n, v in past.items()}
    return {n: v / sum(raw.values()) for n, v in raw.items()}


def combine(found: dict[str, Member], shares: dict[str, float]) -> Member:
    size = max(len(found[n].pmf.probs) for n in shares)
    probs = np.zeros(size)
    for name, share in shares.items():
        p = found[name].pmf.probs
        probs[: len(p)] += share * np.asarray(p)
    probability = sum(share * found[n].probability for n, share in shares.items())
    return Member(Pmf(tuple(probs / probs.sum())), float(probability))


LEVEL = 0.9
RECENT = 36  # months: a war that grows makes older errors too small
STEP = 0.05  # how fast the level answers to a miss (adaptive conformal inference)
CALIBRATED = (0.85, 0.95)


def conformal(errors: Sequence[float], level: float = LEVEL) -> float:
    """Quantile of the past errors that covers `level` of them (split conformal)."""
    if len(errors) < 20:
        return float("nan")
    ordered = sorted(errors)
    if level >= 1:
        return ordered[-1] * 1.25
    rank = int(np.ceil(level * (len(ordered) + 1))) - 1
    return ordered[min(len(ordered) - 1, max(0, rank))]


class AdaptiveMargin:
    """Margin of one country and horizon. It only looks at the recent errors, and widens after
    an outcome outside the interval, narrows after one inside (Gibbs and Candès, 2021). Both
    settings were chosen on the years before `FIRST_SCORED`."""

    def __init__(self, horizon: int) -> None:
        self.horizon = horizon
        self.errors: list[float] = []
        self.margins: list[float] = []
        self.miss = 1 - LEVEL

    def next(self) -> float:
        """Margin for the next origin, from the outcomes known at that origin only."""
        known = len(self.margins) - self.horizon
        if known >= 0 and not np.isnan(self.margins[known]):
            outside = self.errors[known] > self.margins[known]
            self.miss = float(np.clip(self.miss + STEP * (1 - LEVEL - outside), -0.05, 0.5))
        margin = conformal(self.errors[: max(0, known + 1)][-RECENT:], 1 - self.miss)
        self.margins.append(margin)
        return margin

    def seen(self, mean: float, outcome: float) -> None:
        self.errors.append(abs(float(np.log1p(outcome) - np.log1p(mean))))


def interval(mean: float, margin: float) -> tuple[float, float] | None:
    """On the log scale, where the errors of a quiet and of a violent country compare."""
    if np.isnan(margin):
        return None
    centre = np.log1p(mean)
    return float(max(0.0, np.expm1(centre - margin))), float(np.expm1(centre + margin))


def ensemble_name(names: Sequence[str]) -> str:
    return "ensemble(" + "+".join(names) + ")"


def _score(rows: Sequence[tuple[Member, int]]) -> dict[str, float]:
    return {
        "brier": round(
            float(np.mean([brier(m.probability, int(y >= THRESHOLD)) for m, y in rows])), 4
        ),
        "crps": round(float(np.mean([crps(m.pmf, int(min(y, CAP))) for m, y in rows])), 3),
    }


def backtest(
    panel: Panel, watched: Sequence[str], means: MeanModel, shapes: MeanModel | None
) -> dict[str, Any]:
    """Scores per country and horizon, for each model and for the ensembles with and without
    Shape Finder. Weights and margins of an origin come from the origins before it."""
    base = [*MODELS, ML]
    variants = {"ensemble": base} | (
        {"ensemble_with_shapes": [*base, SHAPES]} if shapes is not None else {}
    )
    first = (FIRST_FORECAST - FIRST_YEAR) * 12 + 11
    scored_from = (FIRST_SCORED - FIRST_YEAR) * 12 - 1
    countries: dict[str, dict[str, Any]] = {}
    reliability: dict[str, list[tuple[float, int]]] = {}
    state: dict[tuple[str, int], dict[str, Any]] = {}
    for country in watched:
        row = panel.row(country)
        for slot, h in enumerate(HORIZONS):
            history: list[tuple[dict[str, Member], int]] = []
            margins = {n: AdaptiveMargin(h) for n in (*variants, "climatology")}
            kept: dict[str, list[tuple[Member, int]]] = {}
            covered: dict[str, list[bool]] = {n: [] for n in margins}
            for origin in range(first, panel.last - h + 1):
                found = members(panel, means, shapes, row, origin, slot)
                seen = int(panel.deaths[row, origin + h])
                known = history[: max(0, len(history) - h + 1)]  # outcomes known at the origin
                mixed = {v: combine(found, weights(known, names)) for v, names in variants.items()}
                if origin >= scored_from:
                    for name, member in {**found, **mixed}.items():
                        kept.setdefault(name, []).append((member, seen))
                    reliability.setdefault(str(h), []).append(
                        (round(mixed["ensemble"].probability, 4), int(seen >= THRESHOLD))
                    )
                for name, margin in margins.items():
                    mean = {**found, **mixed}[name].pmf.mean
                    bounds = interval(mean, margin.next())
                    if bounds and origin >= scored_from:
                        covered[name].append(bounds[0] - 0.5 <= seen <= bounds[1] + 0.5)
                    margin.seen(mean, seen)
                history.append((found, seen))
            scores = {name: _score(rows) for name, rows in kept.items()}
            clim = scores["climatology"]
            state[(country, h)] = {"history": history, "margins": margins}
            countries.setdefault(country, {})[str(h)] = {
                "n": len(kept["climatology"]),
                "base_rate": round(
                    float(np.mean([y >= THRESHOLD for _, y in kept["climatology"]])), 3
                ),
                "scores": scores,
                "coverage_90": {
                    n: round(float(np.mean(c)), 3) if c else None for n, c in covered.items()
                },
                **{
                    f"{v}_beats_climatology": scores[v]["brier"] < clim["brier"]
                    and scores[v]["crps"] < clim["crps"]
                    for v in variants
                },
            }
    names = list(countries[watched[0]]["1"]["scores"])
    overall = {
        n: {
            s: round(
                float(np.mean([c[h]["scores"][n][s] for c in countries.values() for h in c])), 4
            )
            for s in ("brier", "crps")
        }
        for n in names
    }
    return {"countries": countries, "overall": overall, "reliability": reliability, "state": state}


def shapes_help(report: dict[str, Any]) -> bool:
    """Shape Finder only stays if the ensemble is better with it on both scores."""
    overall = report["overall"]
    if "ensemble_with_shapes" not in overall:
        return False
    return all(
        overall["ensemble_with_shapes"][s] < overall["ensemble"][s] for s in ("brier", "crps")
    )


def current(
    panel: Panel,
    means: MeanModel,
    shapes: MeanModel | None,
    report: dict[str, Any],
    use_shapes: bool,
) -> list[dict[str, Any]]:
    """Forecasts from the last known month, for the countries and horizons where the ensemble
    beat the climatology. Elsewhere the climatology is issued, and says so."""
    out = []
    names = [*MODELS, ML, *([SHAPES] if use_shapes else [])]
    variant = "ensemble_with_shapes" if use_shapes else "ensemble"
    for country, horizons in report["countries"].items():
        row = panel.row(country)
        for slot, h in enumerate(HORIZONS):
            state = report["state"][(country, h)]
            if horizons[str(h)][f"{variant}_beats_climatology"]:
                found = members(panel, means, shapes, row, panel.last, slot)
                shares = weights(state["history"], names)
                issued, model = combine(found, shares), ensemble_name(names)
                name = variant
            else:
                pmf = climatology([int(min(v, CAP)) for v in panel.deaths[row]], 1.0)
                issued, model, shares = (
                    Member(pmf, pmf.sf(THRESHOLD)),
                    "climatology",
                    {"climatology": 1.0},
                )
                name = "climatology"
            bounds = interval(issued.pmf.mean, state["margins"][name].next())
            coverage = horizons[str(h)]["coverage_90"][name]
            out.append(
                {
                    "country": country, "target": panel.last + h, "horizon": h, "model": model,
                    "probability": round(float(np.clip(issued.probability, 0.005, 0.995)), 4),
                    "expected": round(issued.pmf.mean, 2),
                    "interval": [round(b, 1) for b in bounds] if bounds else None,
                    "weights": {k: round(v, 3) for k, v in shares.items()},
                    "coverage_90": coverage,
                    "calibrated": coverage is not None
                    and CALIBRATED[0] <= coverage <= CALIBRATED[1],
                }
            )  # fmt: skip
    return out


# --- one cycle --------------------------------------------------------------------------------

PROVIDER = "synoesis"
ISSUED_DETAIL = ("model", "horizon", "interval", "weights", "coverage_90", "calibrated")
DEFINITION = (
    "Probabilité d'au moins 25 morts liées aux combats (conflit impliquant un État) dans le "
    "pays pendant le mois."
)


def run_monthly(store: Any, user_agent: str, force: bool = False) -> dict[str, Any]:
    """Backtest and issue once per UCDP release. A forecast already issued is never rewritten."""
    from sqlalchemy import select
    from sqlalchemy.dialects.postgresql import insert

    from synoesis.core.db import session_scope
    from synoesis.core.models import EvalRun, ExternalForecast
    from synoesis.forecast.data import UCDP_COUNTRIES
    from synoesis.forecast.panel import (
        load_panel,
        month_date,
        newer_release,
        panel_key,
        refresh_panel,
    )

    key = panel_key(store)
    if key is None or newer_release(user_agent, key):
        key = refresh_panel(store, user_agent)
    panel = load_panel(store, key)
    run_id = f"{VERSION}_{month_date(panel.last):%Y_%m}"
    with session_scope(readonly=True) as session:
        done = session.scalar(
            select(ExternalForecast.id)
            .where(ExternalForecast.provider == PROVIDER, ExternalForecast.run_id == run_id)
            .limit(1)
        )
    if done and not force:
        return {"run": run_id, "issued": 0}
    watched = [c for c in UCDP_COUNTRIES if c in panel.countries]
    machine = MeanModel(panel, machine_means(panel))
    first = (FIRST_FORECAST - FIRST_YEAR) * 12 - 1
    shapes = MeanModel(
        panel, shape_means(panel, [panel.row(c) for c in watched], range(first, panel.last + 1))
    )
    report = backtest(panel, watched, machine, shapes)
    use_shapes = shapes_help(report)
    issued = current(panel, machine, shapes, report, use_shapes)
    metrics = {
        "run": run_id, "data": key, "threshold": THRESHOLD, "scored_from": FIRST_SCORED,
        "shape_finder": "kept" if use_shapes else "rejected", "overall": report["overall"],
        "countries": report["countries"], "reliability": report["reliability"],
    }  # fmt: skip
    rows = [
        {
            "provider": PROVIDER, "run_id": run_id, "country_code": f["country"],
            "target_month": month_date(f["target"]), "expected_fatalities": float(f["expected"]),
            "probability": float(f["probability"]), "definition": DEFINITION,
            "source_url": "https://ucdp.uu.se/downloads/",
            "detail": {k: f[k] for k in ISSUED_DETAIL},
        }
        for f in issued
    ]  # fmt: skip
    with session_scope() as session:
        session.execute(insert(ExternalForecast).values(rows).on_conflict_do_nothing())
        session.add(
            EvalRun(
                tag=run_id,
                suite="monthly-forecast",
                metrics=metrics,
                model=ensemble_name([*MODELS, ML]),
                items=sum(h["n"] for c in report["countries"].values() for h in c.values()),
            )
        )
    return {"run": run_id, "issued": len(rows), "shape_finder": metrics["shape_finder"],
            "machine_learning": sum(f["model"] != "climatology" for f in issued)}  # fmt: skip
