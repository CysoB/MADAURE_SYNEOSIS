"""Embedding backends: local multilingual model (bge-m3 by default) in CPU batches, or a
deterministic hashing embedder for tests and model-free environments."""

from __future__ import annotations

import hashlib
import re
import threading
from collections import OrderedDict
from functools import lru_cache
from typing import Any, Protocol

import numpy as np

from synoesis.core.config import Settings


class Embedder(Protocol):
    model_name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class EmbedderUnavailableError(RuntimeError):
    """The embedding model could not be loaded (not downloaded, no network, not enough RAM)."""


class SentenceTransformerEmbedder:
    """Loads the model on first use, so a missing model fails the ingestion run with a clear
    error instead of crashing the process that owns the embedder (worker, API)."""

    def __init__(self, model_name: str, batch_size: int) -> None:
        self.model_name = model_name
        self.batch_size = batch_size
        self._model: Any = None
        self._lock = threading.Lock()

    def _load(self) -> Any:
        with self._lock:
            if self._model is None:
                try:
                    from sentence_transformers import SentenceTransformer

                    self._model = SentenceTransformer(self.model_name, device="cpu")
                except Exception as exc:
                    raise EmbedderUnavailableError(
                        f"cannot load embedding model {self.model_name!r} "
                        f"({type(exc).__name__}: {str(exc)[:200]})"
                    ) from exc
            return self._model

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = self._load().encode(
            texts, batch_size=self.batch_size, normalize_embeddings=True, show_progress_bar=False
        )
        return [v.astype(np.float32).tolist() for v in vectors]


class SharedEmbedder:
    """The multilingual MiniLM model held by the model service (see `synoesis.models`). The
    vectors of a few recent questions are kept: a search is often asked again with a filter."""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self._recent: OrderedDict[str, list[float]] = OrderedDict()
        self._lock = threading.Lock()

    def embed(self, texts: list[str]) -> list[list[float]]:
        from synoesis.models.client import shared_models

        if len(texts) != 1:
            return shared_models().embed(texts) if texts else []
        key = texts[0]
        with self._lock:
            if key in self._recent:
                self._recent.move_to_end(key)
                return [self._recent[key]]
        try:
            vector = shared_models().embed(texts)[0]
        except Exception as exc:
            raise EmbedderUnavailableError(
                f"cannot use embedding model {self.model_name!r} "
                f"({type(exc).__name__}: {str(exc)[:200]})"
            ) from exc
        with self._lock:
            self._recent[key] = vector
            if len(self._recent) > 512:
                self._recent.popitem(last=False)
        return [vector]


class HashingEmbedder:
    """Bag of hashed word/char features, L2-normalized. Lexical only: fine for tests and
    pipelines without a model, not for real semantic search."""

    def __init__(self, dim: int = 256) -> None:
        self.model_name = f"hashing-{dim}"
        self.dim = dim

    def _features(self, text: str) -> list[str]:
        lowered = text.lower()
        words = re.findall(r"\w+", lowered)
        if re.search(r"[぀-鿿]", lowered):
            chars = re.sub(r"\s+", "", lowered)
            words += [chars[i : i + 2] for i in range(len(chars) - 1)]
        return words

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            vec = np.zeros(self.dim, dtype=np.float32)
            for feature in self._features(text):
                digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
                index = int.from_bytes(digest[:4], "little") % self.dim
                vec[index] += 1.0 if digest[4] & 1 else -1.0
            norm = float(np.linalg.norm(vec))
            out.append((vec / norm if norm else vec).tolist())
        return out


@lru_cache(maxsize=1)
def get_embedder(backend: str, model_name: str, batch_size: int) -> Embedder:
    if backend == "hashing":
        return HashingEmbedder()
    from synoesis.models.engine import MINILM

    if model_name == MINILM:
        return SharedEmbedder(model_name)
    return SentenceTransformerEmbedder(model_name, batch_size)


def embedder_from_settings(settings: Settings) -> Embedder:
    return get_embedder(
        settings.embedding_backend, settings.embedding_model, settings.embedding_batch_size
    )
