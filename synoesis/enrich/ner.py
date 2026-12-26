"""Named-entity recognition with GLiNER (multilingual, zero-shot labels). The model is
loaded on first use and run on overlapping windows, since GLiNER reads ~384 tokens."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Protocol

from synoesis.core.config import Settings

LABELS = [
    "person",
    "organization",
    "location",
    "country",
    "city",
    "facility",
    "armed_group",
    "event",
]
# Labels whose entities are resolved with the gazetteer rather than Wikidata.
PLACE_LABELS = {"location", "country", "city"}
WINDOW_CHARS = 1200
OVERLAP_CHARS = 150


@dataclass(frozen=True)
class Span:
    text: str
    label: str
    start: int
    end: int
    score: float


class NerModel(Protocol):
    def predict(self, text: str, threshold: float) -> list[Span]: ...


def windows(text: str) -> list[tuple[int, str]]:
    if len(text) <= WINDOW_CHARS:
        return [(0, text)]
    out, start = [], 0
    while start < len(text):
        out.append((start, text[start : start + WINDOW_CHARS]))
        start += WINDOW_CHARS - OVERLAP_CHARS
    return out


def merge_spans(spans: list[Span]) -> list[Span]:
    """Drop duplicates from window overlaps and overlapping spans (keep the best score)."""
    kept: list[Span] = []
    for span in sorted(spans, key=lambda s: (-s.score, s.start)):
        if all(span.end <= k.start or span.start >= k.end for k in kept):
            kept.append(span)
    return sorted(kept, key=lambda s: s.start)


class GlinerNer:
    """GLiNER, loaded on first use. `dtype="bfloat16"` halves memory on CPU (the mDeBERTa
    vocabulary embedding alone is ~770 MB in float32)."""

    def __init__(self, model_name: str, dtype: str = "float32") -> None:
        self.model_name = model_name
        self.dtype = dtype
        self._model: Any = None
        self._lock = threading.Lock()

    def _load(self) -> Any:
        with self._lock:
            if self._model is None:
                import torch
                from gliner import GLiNER

                model = GLiNER.from_pretrained(self.model_name)
                if self.dtype == "bfloat16":
                    model = model.to(torch.bfloat16)
                self._model = model.eval()
            return self._model

    def predict(self, text: str, threshold: float) -> list[Span]:
        import torch

        from synoesis.processing.segment import spaced

        model = self._load()
        original = text
        text, offsets = spaced(original)  # Chinese, Japanese, Korean: words set apart
        prompts = [label.replace("_", " ") for label in LABELS]
        parts = list(windows(text))
        if not parts:
            return []
        with torch.inference_mode():  # all windows of a document in one batch
            results = model.batch_predict_entities(
                [w for _, w in parts], prompts, threshold=threshold
            )
        spans: list[Span] = []
        for (offset, _), entities in zip(parts, results, strict=True):
            for ent in entities:
                spans.append(
                    Span(
                        text=ent["text"],
                        label=ent["label"].replace(" ", "_"),
                        start=offset + int(ent["start"]),
                        end=offset + int(ent["end"]),
                        score=float(ent["score"]),
                    )
                )
        if text is not original and text != original:
            spans = [_in_original(s, original, offsets) for s in spans]
        return merge_spans(spans)


class SharedNer:
    """The same model, held by the model service."""

    def predict(self, text: str, threshold: float) -> list[Span]:
        from synoesis.models.client import shared_models
        from synoesis.processing.segment import spaced

        original = text
        text, offsets = spaced(original)
        parts = list(windows(text))
        if not parts:
            return []
        prompts = [label.replace("_", " ") for label in LABELS]
        found = shared_models().ner([w for _, w in parts], prompts, threshold)
        spans = [
            Span(window[start:end], label.replace(" ", "_"), offset + start, offset + end, score)
            for (offset, window), rows in zip(parts, found, strict=True)
            for start, end, label, score in rows
        ]
        if text != original:
            spans = [_in_original(s, original, offsets) for s in spans]
        return merge_spans(spans)


def build_ner(settings: Settings) -> NerModel:
    if settings.ner_model == "urchade/gliner_multi-v2.1":
        return SharedNer()
    return GlinerNer(settings.ner_model, settings.ner_dtype)


def _in_original(span: Span, original: str, offsets: list[int]) -> Span:
    start, end = offsets[span.start], offsets[span.end - 1] + 1
    return Span(original[start:end], span.label, start, end, span.score)
