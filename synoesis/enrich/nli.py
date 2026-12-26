"""Contradiction detection between claims of the same event with a multilingual NLI model.
The check is symmetric (A vs B and B vs A) and only compares claims from different
documents."""

from __future__ import annotations

import threading
from typing import Any, Protocol

from synoesis.core.config import Settings


class NliModel(Protocol):
    def contradiction(self, premise: str, hypothesis: str) -> float: ...


class EntailmentModel(Protocol):
    def scores(self, premise: str, hypothesis: str) -> dict[str, float]:
        """Probabilities of entailment, neutral and contradiction."""
        ...


class TransformersNli:
    def __init__(self, model_name: str, dtype: str = "float32") -> None:
        self.model_name = model_name
        self.dtype = dtype
        self._pipe: Any = None
        self._lock = threading.Lock()

    def _load(self) -> Any:
        with self._lock:
            if self._pipe is None:
                import torch
                from transformers import pipeline

                self._pipe = pipeline(
                    "text-classification",
                    model=self.model_name,
                    device="cpu",
                    top_k=None,
                    dtype=torch.bfloat16 if self.dtype == "bfloat16" else torch.float32,
                )
            return self._pipe

    def scores(self, premise: str, hypothesis: str) -> dict[str, float]:
        out = self._load()({"text": premise[:1000], "text_pair": hypothesis[:1000]})
        rows = out[0] if out and isinstance(out[0], list) else out
        return {r["label"].lower(): float(r["score"]) for r in rows}

    def contradiction(self, premise: str, hypothesis: str) -> float:
        return self.scores(premise, hypothesis).get("contradiction", 0.0)


class SharedNli:
    """The same model, held by the model service."""

    def scores(self, premise: str, hypothesis: str) -> dict[str, float]:
        return self.scores_many([(premise, hypothesis)])[0]

    def scores_many(self, pairs: list[tuple[str, str]]) -> list[dict[str, float]]:
        from synoesis.models.client import shared_models

        return shared_models().nli(pairs)

    def contradiction(self, premise: str, hypothesis: str) -> float:
        return self.scores(premise, hypothesis).get("contradiction", 0.0)


def build_nli(settings: Settings) -> SharedNli | TransformersNli:
    from synoesis.models.engine import MDEBERTA

    if settings.nli_model == MDEBERTA:
        return SharedNli()
    return TransformersNli(settings.nli_model, settings.ner_dtype)


def contradiction_score(model: NliModel, a: str, b: str) -> float:
    """The lower of both readings: two sentences that contradict each other do so both ways."""
    return min(model.contradiction(a, b), model.contradiction(b, a))
