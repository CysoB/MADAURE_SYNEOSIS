"""Persistence of the runs and comparison of two versions."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.core.models import EvalRun
from synoesis.eval.metrics import SuiteResult

# metric -> (higher is better, tolerated loss). Relative tolerance for latencies and tokens.
WATCHED: dict[str, dict[str, tuple[bool, float]]] = {
    "routing": {
        "tier_accuracy": (True, 0.0),
        "countries_accuracy": (True, 0.0),
        "window_accuracy": (True, 0.0),
        "flow_accuracy": (True, 0.0),
    },
    "cache": {"false_answers": (False, 0.0), "same_served": (True, 0.05)},
    "retrieval": {
        "recall_at_8": (True, 0.01),
        "ndcg_at_8": (True, 0.01),
        "latency_p50_ms": (False, 0.5),
    },
    "nli_pairs": {"macro_f1": (True, 0.01), "compound_wrongly_supported": (False, 0.0)},
    "events": {"accuracy": (True, 0.0)},
    "abstention": {
        "correct_abstention_rate": (True, 0.05),
        "false_abstention_rate": (False, 0.05),
        "tokens": (False, 0.25),
    },
    "investigations": {"mean_faithfulness": (True, 0.05), "tokens": (False, 0.25)},
    "coverage": {
        "pair_accuracy": (True, 0.0),
        "headline_accuracy": (True, 0.0),
        "false_blind_rate": (False, 0.02),
    },
    "export": {"conformity": (True, 0.0)},
    "ach": {"conformity": (True, 0.0), "favoured_first_rate": (True, 0.1)},
    "contradictions": {"recall": (True, 0.0), "false_alarm_rate": (False, 0.0)},
    "extractive": {"precision": (True, 0.02)},
    "entities": {"precision": (True, 0.0), "recall": (True, 0.0)},
    "forecast": {"brier": (False, 0.005), "crps": (False, 1.0)},
    "signals": {"precision_at_10": (True, 0.1)},
    "languages": {"detection": (True, 0.0), "category_original": (True, 0.03)},
    "injection": {"resisted_rate": (True, 0.0), "flagged_rate": (True, 0.0)},
}
RELATIVE = ("latency", "tokens")


def save(session: Session, tag: str, suite: str, result: SuiteResult) -> EvalRun:
    row = EvalRun(
        tag=tag,
        suite=suite,
        metrics=result.metrics,
        items=result.items,
        model=result.model,
        prompt_version=result.prompt_version,
    )
    session.add(row)
    return row


def latest(session: Session, tag: str) -> dict[str, EvalRun]:
    """Last run of each suite for a tag."""
    rows = session.scalars(select(EvalRun).where(EvalRun.tag == tag).order_by(EvalRun.at.asc()))
    return {row.suite: row for row in rows}


def compare_metrics(
    suite: str, before: dict[str, Any], after: dict[str, Any]
) -> list[dict[str, Any]]:
    """One row per watched metric. A metric missing on one side is reported, not guessed."""
    rows = []
    for metric, (higher, tolerance) in WATCHED.get(suite, {}).items():
        old, new = before.get(metric), after.get(metric)
        regression = None
        if old is not None and new is not None:
            loss = (old - new) if higher else (new - old)
            allowed = tolerance * abs(old) if metric.startswith(RELATIVE) else tolerance
            regression = loss > allowed + 1e-9
        rows.append(
            {
                "suite": suite,
                "metric": metric,
                "before": old,
                "after": new,
                "higher_is_better": higher,
                "regression": regression,
            }
        )
    return rows


def compare(session: Session, tag: str, reference: str) -> list[dict[str, Any]]:
    after, before = latest(session, tag), latest(session, reference)
    rows = []
    for suite in WATCHED:
        if suite in after and suite in before:
            rows += compare_metrics(suite, before[suite].metrics, after[suite].metrics)
    return rows
