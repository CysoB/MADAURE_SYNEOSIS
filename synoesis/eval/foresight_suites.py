"""Entity merging, forecasts and signals: measured on labels, on the past, or on the triage."""

from __future__ import annotations

from sqlalchemy import select

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import Entity, EvalRun, WeakSignal
from synoesis.eval.metrics import SuiteResult, by_language, labels, rate
from synoesis.eval.schemas import EntityPairItem, load_items


def run_entities(settings: Settings) -> SuiteResult:
    """Do the rules see that two names are one actor, and that two others are not?"""
    from synoesis.enrich.entity_merge import identity

    items = load_items("entities", EntityPairItem)

    def same(item: EntityPairItem) -> bool:
        one, two = (
            identity(Entity(name=name, entity_type=kind, wikidata_qid=None))
            for name, kind in ((item.a, item.a_type), (item.b, item.b_type))
        )
        return one is not None and one == two

    found = {i.id: same(i) for i in items}
    good = {i.id: float(found[i.id] == i.same) for i in items}
    merged = [i for i in items if found[i.id]]
    to_merge = [i for i in items if i.same]
    return SuiteResult(
        {
            "precision": rate(sum(i.same for i in merged), len(merged)),
            "recall": rate(sum(found[i.id] for i in to_merge), len(to_merge)),
            "errors": [i.id for i in items if not good[i.id]],
            "by_language": {"accuracy": by_language(items, lambda i: good[i.id])},
            **labels(items, good),
        },
        len(items),
        "rules",
    )


def run_forecast(settings: Settings) -> SuiteResult:
    """The chronological backtest of the last monthly cycle: every score is on a month the
    model had not seen. Nothing to label."""
    with session_scope(readonly=True) as session:
        row = session.scalars(
            select(EvalRun)
            .where(EvalRun.suite == "monthly-forecast")
            .order_by(EvalRun.at.desc())
            .limit(1)
        ).first()
        if row is None:
            raise RuntimeError("no monthly cycle yet: synoesis forecast monthly")
        metrics, items, model = row.metrics, row.items, row.model
    overall = metrics["overall"]
    ours, base = overall["ensemble"], overall["climatology"]
    return SuiteResult(
        {
            "brier": ours["brier"], "crps": ours["crps"],
            "brier_climatology": base["brier"], "crps_climatology": base["crps"],
            "brier_skill": round(1 - ours["brier"] / base["brier"], 3),
            "models": overall, "data": metrics["data"],
        },
        items, model,
    )  # fmt: skip


def run_signals(settings: Settings) -> SuiteResult:
    """Share of the best-scored signals the analyst kept. None until some were sorted."""
    from synoesis.analysis.weak_signals import precision_at

    with session_scope(readonly=True) as session:
        rows = session.scalars(select(WeakSignal)).all()
        decided = sum(r.status != "new" for r in rows)
        return SuiteResult(
            {"precision_at_10": precision_at(rows, 10), "precision_at_30": precision_at(rows, 30),
             "sorted": decided, "waiting": len(rows) - decided},
            decided, "rules",
        )  # fmt: skip
