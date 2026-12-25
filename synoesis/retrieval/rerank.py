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

    def __init__(self, model_name: str, top: int = 20) -> None:
        from synoesis.processing.onnx_models import OnnxModel

        self.model_name, self.top = model_name, top
        self._model = OnnxModel(model_name)

    def scores(self, pairs: list[tuple[str, str]]) -> list[float]:
        order = sorted(range(len(pairs)), key=lambda i: len(pairs[i][1]))
        out = [0.0] * len(pairs)
        for start in range(0, len(order), 8):  # texts of one length together: little padding
            batch = order[start : start + 8]
            logits, _ = self._model.run([(pairs[i][0], pairs[i][1][:900]) for i in batch], 192)
            for i, value in zip(batch, logits[:, 0], strict=True):
                out[i] = float(value)
        return out

    def rerank(self, query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        head, tail = chunks[: self.top], chunks[self.top :]
        if not head:
            return chunks
        for chunk, score in zip(head, self.scores([(query, c.text) for c in head]), strict=True):
            chunk.score = score
        return sorted(head, key=lambda c: c.score, reverse=True) + tail


def build_reranker(settings: Settings) -> Reranker:
    if settings.rerank_enabled or settings.reranker == "heavy":
        return CrossEncoderReranker(settings.rerank_model)
    if settings.reranker == "light" and settings.embedding_backend != "hashing":
        return OnnxReranker(settings.rerank_light_model, settings.rerank_k)
    return NoopReranker()
