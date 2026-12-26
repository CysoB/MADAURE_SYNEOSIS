"""Second opinion on the questions no rule recognises: look up (T1) or investigate (T2)?

A logistic regression on the embedding already computed for the search. It never overrides a
rule, never picks a tool or a document, and stays silent under its confidence threshold: the
question then takes the short route, which abstains by itself when it finds nothing."""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)
WEIGHTS = Path(__file__).with_name("route_weights.json")
EXAMPLES = Path(__file__).parent.parent / "eval" / "datasets" / "routing_train.txt"


def examples() -> list[tuple[str, int]]:
    rows = []
    for line in EXAMPLES.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            tier, question = line.split("|", 1)
            rows.append((question, int(tier == "T2")))
    return rows


def fit(vectors: np.ndarray, labels: np.ndarray, l2: float = 0.02) -> tuple[np.ndarray, float]:
    """Plain gradient descent with both classes given the same weight: no random start."""
    weights, bias = np.zeros(vectors.shape[1]), 0.0
    share = labels.mean()
    balance = np.where(labels == 1, 0.5 / share, 0.5 / (1 - share))
    for _ in range(3000):
        error = (1 / (1 + np.exp(-(vectors @ weights + bias))) - labels) * balance
        weights -= 2.0 * (vectors.T @ error / len(labels) + l2 * weights)
        bias -= 2.0 * error.mean()
    return weights, bias


@lru_cache(maxsize=1)
def _model() -> tuple[np.ndarray, float, float, str] | None:
    try:
        saved = json.loads(WEIGHTS.read_text(encoding="utf-8"))
    except OSError:
        return None
    return np.array(saved["weights"]), saved["bias"], saved["threshold"], saved["embedding"]


def investigate_probability(question: str) -> float | None:
    """None when there is no opinion to give: another embedding model, or models down."""
    from synoesis.core.config import get_settings
    from synoesis.processing.embeddings import embedder_from_settings

    model, embedder = _model(), embedder_from_settings(get_settings())
    if model is None or embedder.model_name != model[3]:
        return None
    try:
        vector = np.array(embedder.embed([question])[0])
    except Exception as exc:
        log.warning("route classifier silent: %s", type(exc).__name__)
        return None
    return float(1 / (1 + np.exp(-(vector @ model[0] + model[1]))))


def threshold() -> float:
    model = _model()
    return model[2] if model else 1.0
