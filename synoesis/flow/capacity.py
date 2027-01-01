"""What the machine can do with given settings: rates, backlog, freshness, memory.

The same calculation serves the screen (« what would this change? ») and the alert on a growing
backlog. It starts from measures: the calibration for each step, the last days for what the
sources bring. Without a calibration it says so, and gives nothing rather than a guess."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from synoesis.core.models import Calibration, Source
from synoesis.core.resources import Budget
from synoesis.flow.settings import FlowSettings, current

BASE_MB = 1800  # programs at rest and data containers, before any measure
ANALYSIS = ("entities", "rules")
USUAL_HOURS = 72
_base: dict[str, float] = {}


def last_calibration(session: Session) -> Calibration | None:
    return session.scalar(select(Calibration).order_by(Calibration.id.desc()).limit(1))


def base_mb() -> int:
    """Memory of the platform at rest, as the last calibration measured it."""
    from synoesis.core.db import session_scope

    if not _base or time.monotonic() - _base["at"] > 300:
        found = BASE_MB
        try:
            with session_scope() as session:
                row = last_calibration(session)
                found = int((row.machine.get("base_mb") if row else None) or BASE_MB)
        except Exception:
            found = int(_base.get("mb", BASE_MB))
        _base.update(at=time.monotonic(), mb=found)
    return int(_base["mb"])


def budget(flow: FlowSettings | None = None) -> Budget:
    """Tokens left for the tasks once the platform at rest is paid."""
    flow = flow or current()
    return Budget(
        mb=max(600, flow.memory_mb - base_mb()), cores=max(1, flow.cores), shares=flow.shares,
        analysis_min=flow.analysis_min / 100,
    )  # fmt: skip


# --- what comes in ------------------------------------------------------------------------------

_YIELD = text("""
select source_id, count(*) as n from documents
where collected_at > :last - make_interval(hours => :hours) and collected_at <= :last
  and duplicate_of is null
group by 1
""")


def usual_yield(session: Session, hours: int = USUAL_HOURS) -> dict[str, float]:
    """New articles an hour of each source, over the last days it was really collected: a pause
    of the collection must not make the sources look empty."""
    last = session.scalar(text("select max(collected_at) from documents"))
    if last is None:
        return {}
    first = session.scalar(
        text(
            "select count(distinct date_trunc('hour', started_at)) from ingest_runs where "
            "started_at > :last - make_interval(hours => :hours) and status = 'success'"
        ),
        {"last": last, "hours": hours},
    )
    active = max(1, int(first or 1))  # hours with at least one collection
    rows = session.execute(_YIELD, {"last": last, "hours": hours})
    return {str(r.source_id): r.n / active for r in rows}


def rhythm(session: Session, flow: FlowSettings) -> list[dict[str, Any]]:
    """Each source that would run: family, priority, minutes between two visits, usual yield."""
    from synoesis.flow.sources import control_of, plan

    usual = usual_yield(session)
    out = []
    for row, minutes in plan(session, flow, usual):
        control = control_of(row)
        out.append(
            {
                "id": row.id, "family": row.source_kind or "média", "priority": control.priority,
                "minutes": minutes, "per_hour": usual.get(row.id, 0.0), "mode": control.mode,
                "language": row.language,
            }
        )  # fmt: skip
    return out


def estimate(
    flow: FlowSettings, steps: dict[str, Any], sources: list[dict[str, Any]], waiting: int,
    base: int, now: datetime,
) -> dict[str, Any]:  # fmt: skip
    """Effect of these settings. Pure: same inputs, same answer."""
    brought = sum(s["per_hour"] for s in sources)
    incoming = min(brought, flow.collect_per_hour) if flow.collect_per_hour else brought
    to_read = incoming * (
        1
        - (
            sum(s["per_hour"] for s in sources if s["mode"] == "métadonnées") / brought
            if brought
            else 0
        )
    )
    out: dict[str, Any] = {
        "incoming_per_hour": round(incoming), "to_analyse_per_hour": round(to_read),
        "waiting": waiting, "measured": bool(steps), "warnings": [], "reasons": [],
    }  # fmt: skip
    notes: list[str] = out["warnings"]

    def rate(name: str) -> float | None:
        found = (steps.get(name) or {}).get("per_minute")
        return float(found) * 60 if found else None

    possible = None
    each = [rate(n) for n in ANALYSIS]
    if all(each):
        # Entities, then rules: an article costs the sum of both.
        alone = 1 / sum(1 / e for e in each if e)
        cost = {
            "embed": to_read / (rate("embed") or float("inf")),
            "translate": _translate_load(flow, steps, sources),
        }
        duty = _mean_duty(flow)
        # The other groups take what they need, never more than leaves the analysis its least.
        others = min(duty * (1 - flow.analysis_min / 100), sum(cost.values()))
        mine = max(duty * flow.analysis_min / 100, duty - others)
        if flow.steps["entities"] != "on" or flow.steps["rules"] != "on" or not flow.analyse:
            mine = 0.0
        possible = alone * mine
        if flow.analyse_per_hour:
            possible = min(possible, flow.analyse_per_hour)
        out["analysis_time_share"] = round(mine, 2)
    out["analysis_per_hour"] = None if possible is None else round(possible)
    gain = None if possible is None else possible - to_read
    out["margin_per_hour"] = None if gain is None else round(gain)
    out["hours_to_clear"] = (
        0.0 if not waiting else None if gain is None or gain <= 0 else round(waiting / gain, 1)
    )
    if gain is not None and gain < 0:
        notes.append(
            f"Retard : environ {round(-gain)} articles de plus par heure. Ils restent en file."
        )
    if possible is None:
        notes.append("Pas de calibration : débit d'analyse inconnu. Lancer « Recalibrer ».")
    out["freshness"] = _freshness(flow, sources, incoming / brought if brought else 1.0)
    late = [f["family"] for f in out["freshness"] if f["tenable"] is False]
    if late:
        notes.append(f"Cible de fraîcheur non tenable : {', '.join(late)}.")
    heaviest = max((int(s.get("mb") or 0) for s in steps.values()), default=0)
    out["memory_mb"] = base + heaviest if steps else None
    out["memory_budget_mb"] = flow.memory_mb
    if steps and base + heaviest > flow.memory_mb:
        notes.append(
            f"Mémoire : il faut environ {base + heaviest} Mo, le budget est de {flow.memory_mb}. "
            "Les étapes passeront une à une, plus lentement."
        )
    if not flow.collect:
        notes.append("Collecte en pause : rien n'entre tant qu'elle n'est pas relancée.")
    if not flow.analyse:
        notes.append("Analyse en pause : les articles collectés attendent en file.")
    return out


def _mean_duty(flow: FlowSettings) -> float:
    """Share of the time worked, over a week of the chosen hours."""
    start = datetime(2024, 1, 1)  # a Monday
    hours = [start + timedelta(hours=h) for h in range(168)]
    return sum(0.0 if flow.paused(h) else flow.duty(h) for h in hours) / 168


def _translate_load(
    flow: FlowSettings, steps: dict[str, Any], sources: list[dict[str, Any]]
) -> float:
    found = (steps.get("translate") or {}).get("per_minute")
    if flow.steps["translate"] != "on" or not found:
        return 0.0
    asked = {c.split("-")[0] for c in flow.translate_languages}
    foreign = sum(
        s["per_hour"]
        for s in sources
        if (code := (s["language"] or "").split("-")[0]) != "fr" and (not asked or code in asked)
    )
    # Measured with the first sentences; a headline alone or a whole text costs another amount.
    weight = {"titres": 0.35, "début": 1.0, "texte": 4.0}[flow.translate_scope]
    return float(foreign * weight / (found * 60))


def _freshness(
    flow: FlowSettings, sources: list[dict[str, Any]], served: float
) -> list[dict[str, Any]]:
    """An article waits half of the time between two visits on average. What the publisher takes
    to fill its feed is not in it: the real figure is always a little higher."""
    out = []
    for family, target in flow.freshness.items():
        mine = [s for s in sources if s["family"] == family]
        weight = sum(s["per_hour"] for s in mine)
        if not mine:
            continue
        if weight:
            half = sum(s["minutes"] * s["per_hour"] for s in mine) / weight / 2
        else:
            half = sum(s["minutes"] for s in mine) / len(mine) / 2
        expected = half / max(0.05, served)
        out.append(
            {
                "family": family, "target_min": target, "expected_min": round(expected),
                "sources": len(mine), "tenable": expected <= target,
            }
        )  # fmt: skip
    return out


def measured_rates(path: Path = Path("var/heavy.jsonl"), least: int = 150) -> dict[str, float]:
    """Articles a minute of each stage at work, from its last turns: nothing beats it."""
    done: dict[str, list[float]] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-4000:]
    except OSError:
        return {}
    since = (datetime.now(UTC) - timedelta(days=7)).isoformat()
    for line in reversed(lines):
        row = json.loads(line)
        if row["ended_at"] < since or not row.get("documents") or "group" not in row:
            continue
        total = done.setdefault(row["task"], [0.0, 0.0])
        if total[0] < 2000:  # the last ones only: the machine or the models may have changed
            total[0] += row["documents"]
            total[1] += row["seconds"]
    return {k: n * 60 / s for k, (n, s) in done.items() if n >= least and s > 0}


def known_rates(steps: dict[str, Any], seen: dict[str, float]) -> dict[str, Any]:
    """The calibration gives every stage; the real work corrects those it has seen enough of."""
    return {
        name: {**step, "per_minute": seen.get(name, step.get("per_minute"))}
        for name, step in steps.items()
    }


def waiting_now(session: Session) -> int:
    """Articles whose local analysis is not finished."""
    from synoesis.enrich.pipeline import waiting
    from synoesis.flow.embed import to_embed

    found = waiting(session)
    first = session.scalar(select(func.count()).select_from(to_embed().subquery())) or 0
    return first + found["entities"] + found["rules"]


def forecast(session: Session, flow: FlowSettings, now: datetime) -> dict[str, Any]:
    row = last_calibration(session)
    found = estimate(
        flow, known_rates(row.steps if row else {}, measured_rates()),
        rhythm(session, flow), waiting_now(session),
        int((row.machine.get("base_mb") if row else None) or BASE_MB), now,
    )  # fmt: skip
    found["calibrated_at"] = row.at.isoformat() if row else None
    found["sources"] = session.scalar(
        select(func.count()).select_from(Source).where(Source.status.in_(("active", "probation")))
    )
    return found
