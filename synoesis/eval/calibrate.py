"""Proposes NLI thresholds per language from `nli_pairs`. It proposes; the configuration decides.

Supporting a false claim is worse than marking a true one weak, so the entailment threshold
must first reach a precision target, then keep the most recall. Half of the pairs choose the
threshold and the other half checks it, both ways, because the sets are small."""

from __future__ import annotations

from typing import Any

from synoesis.core.config import Settings
from synoesis.eval.metrics import f1, mean, precision_recall
from synoesis.eval.schemas import NliItem, load_items

GRID = [round(0.30 + 0.05 * i, 2) for i in range(14)]
VERDICTS = ("supported", "contradicted", "unsupported")
MIN_GAIN = 0.05  # below this, the default thresholds stay


def decide(scores: dict[str, float], entail_at: float, contra_at: float) -> str:
    """Same order as the verifier. An undecided claim is `weak`, never `unsupported`."""
    if scores["entailment"] >= entail_at:
        return "supported"
    if scores["contradiction"] >= contra_at:
        return "contradicted"
    low = scores["entailment"] < 0.35 and scores["contradiction"] < 0.35
    return "unsupported" if low else "weak"


def macro_f1(
    items: list[NliItem], scores: dict[str, dict[str, float]], limits: tuple[float, float]
) -> tuple[float, float]:
    """(macro F1, precision on `supported`)."""
    pairs = [(i.verdict, decide(scores[i.id], *limits)) for i in items]
    table = precision_recall(pairs, VERDICTS)
    value = mean(f1(v["precision"], v["recall"]) for v in table.values()) or 0.0
    precision = table["supported"]["precision"]
    return value, 1.0 if precision is None else precision


def best(
    items: list[NliItem], scores: dict[str, dict[str, float]], default: tuple[float, float]
) -> tuple[float, float]:
    def rank(limits: tuple[float, float]) -> tuple[bool, float, float]:
        value, precision = macro_f1(items, scores, limits)
        distance = abs(limits[0] - default[0]) + abs(limits[1] - default[1])
        return precision >= 0.95, round(value, 4), -distance

    return max(((e, c) for e in GRID for c in GRID), key=rank)


def calibrate(settings: Settings) -> dict[str, dict[str, Any]]:
    from synoesis.eval.suites import nli_scores

    items = [i for i in load_items("nli_pairs", NliItem) if not i.compound]
    scores = nli_scores(items)
    high = settings.nli_doubt_band[1]
    default = (high, high)
    out = {}
    for language in sorted({i.language for i in items}):
        rows = [i for i in items if i.language == language]
        halves = rows[::2], rows[1::2]
        checked = [
            (
                macro_f1(test, scores, best(fit, scores, default))[0],
                macro_f1(test, scores, default)[0],
            )
            for fit, test in (halves, halves[::-1])
        ]
        tuned, current = (sum(c[i] for c in checked) / 2 for i in (0, 1))
        proposal = best(rows, scores, default)
        value, precision = macro_f1(rows, scores, proposal)
        out[language] = {
            "items": len(rows),
            "proposal": proposal,
            "macro_f1": round(value, 3),
            "supported_precision": round(precision, 3),
            "default_macro_f1": round(macro_f1(rows, scores, default)[0], 3),
            "held_out": round(tuned, 3),
            "held_out_default": round(current, 3),
            "adopt": tuned - current >= MIN_GAIN,
        }
    return out
