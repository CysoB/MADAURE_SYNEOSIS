"""Contradiction detection between claims of the same event with a multilingual NLI model.
The check is symmetric (A vs B and B vs A) and only compares claims from different
documents."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol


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


def contradiction_score(model: NliModel, a: str, b: str) -> float:
    return max(model.contradiction(a, b), model.contradiction(b, a))


@dataclass(frozen=True)
class ClaimText:
    id: str
    document_id: str
    text: str


def find_contradictions(
    model: NliModel, new: ClaimText, others: Sequence[ClaimText], threshold: float
) -> list[tuple[str, str, float]]:
    """Pairs (a_id, b_id, score) with a_id < b_id whose contradiction score reaches the
    threshold; claims of the same document are never compared."""
    found = []
    for other in others:
        if other.document_id == new.document_id or other.id == new.id:
            continue
        score = contradiction_score(model, new.text, other.text)
        if score >= threshold:
            a, b = sorted((new.id, other.id))
            found.append((a, b, round(score, 3)))
    return found
