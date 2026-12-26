"""Cross-encoder reranking: a small quantised model by default, a large one on request."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from synoesis.core.config import Settings
    from synoesis.retrieval.hybrid_search import RetrievedChunk


class Reranker(Protocol):
    def rerank(self, query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]: ...


class NoopReranker:
    def rerank(self, query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        return chunks


class CrossEncoderReranker:
    def __init__(self, model_name: str) -> None:
        from sentence_transformers import CrossEncoder

        self.model_name = model_name
        self._model: Any = CrossEncoder(model_name, device="cpu", max_length=512)

    def rerank(self, query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        if not chunks:
            return chunks
        scores = self._model.predict([(query, c.text) for c in chunks], batch_size=16)
        for chunk, score in zip(chunks, scores, strict=True):
            chunk.score = float(score)
        return sorted(chunks, key=lambda c: c.score, reverse=True)


class OnnxReranker:
    """Light multilingual cross-encoder. Only the first candidates are read again."""

    def __init__(self, model_name: str, top: int = 10, length: int = 128) -> None:
        self.model_name, self.top, self.length = model_name, top, length

    def scores(self, query: str, texts: list[str]) -> list[float]:
        from synoesis.models.client import shared_models

        return shared_models().rerank(query, texts, self.length)

    def rerank(self, query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        head, tail = chunks[: self.top], chunks[self.top :]
        if not head:
            return chunks
        for chunk, score in zip(head, self.scores(query, [c.text for c in head]), strict=True):
            chunk.score = score
        # The hybrid score has another scale: without this, a passage nobody read again would
        # pass in front of the ones read again when freshness is added.
        last = min(c.score for c in head)
        for place, chunk in enumerate(tail, 1):
            chunk.score = last - place
        return sorted(head, key=lambda c: c.score, reverse=True) + tail


def build_reranker(settings: Settings) -> Reranker:
    if settings.rerank_enabled or settings.reranker == "heavy":
        return CrossEncoderReranker(settings.rerank_model)
    if settings.reranker == "light" and settings.embedding_backend != "hashing":
        return OnnxReranker(settings.rerank_light_model, settings.rerank_k, settings.rerank_tokens)
    return NoopReranker()
