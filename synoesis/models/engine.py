"""The local models, on ONNX Runtime, loaded on demand and freed when idle.

PyTorch alone took 1.1 GB per program. These copies (see `quantise.py`) give the same answers
in a fraction of it, and models of one family share their tokenizer (270 MB each)."""

from __future__ import annotations

import gc
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import psutil

log = logging.getLogger(__name__)
FOLDER = Path("var/models")
NLI_LABELS = ("entailment", "neutral", "contradiction")
ENT, SEP = "<<ENT>>", "<<SEP>>"
MAX_WIDTH, MAX_WORDS = 12, 384
_WORD = re.compile(r"\w+(?:[-_]\w+)*|\S")


@dataclass(frozen=True)
class Spec:
    repo: str
    file: str  # in var/models, else in the repository
    fallback: str
    family: str  # models of one family share a tokenizer
    tokenizer_repo: str
    need_mb: int


MINILM = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
RERANKER = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
MDEBERTA = "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7"
GLINER = "onnx-community/gliner_multi-v2.1"
GUARD = "meta-llama/Llama-Prompt-Guard-2-86M"
QINT8 = "onnx/model_qint8_avx512_vnni.onnx"
SPECS = {
    "embed": Spec(MINILM, "embed.onnx", QINT8, "xlmr", MINILM, 200),
    "rerank": Spec(RERANKER, "rerank.onnx", QINT8, "xlmr", MINILM, 200),
    # The entity tokenizer is the same one with two markers more.
    "nli": Spec(MDEBERTA, "nli.onnx", "onnx/model_quantized.onnx", "mdeberta", GLINER, 400),
    "ner": Spec(GLINER, "ner.onnx", "onnx/model_quantized.onnx", "mdeberta", GLINER, 500),
    "guard": Spec(GUARD, "guard.onnx", "", "guard", GUARD, 350),
}


def _snapshot(repo: str, wanted: str) -> Path:
    from huggingface_hub import hf_hub_download

    try:
        return Path(hf_hub_download(repo, wanted, local_files_only=True))
    except Exception:
        return Path(hf_hub_download(repo, wanted))


@dataclass
class Loaded:
    session: Any
    inputs: set[str]
    used: float = field(default_factory=time.monotonic)


class ModelHouse:
    """One copy of each model. Calls are served one at a time: the processor is the limit."""

    def __init__(self, threads: int = 4, max_mb: int = 1000, idle_s: float = 300) -> None:
        self.threads, self.max_mb, self.idle_s = threads, max_mb, idle_s
        self.gpu = False
        self._lock = threading.RLock()
        self._models: dict[str, Loaded] = {}
        self._tokenizers: dict[str, Any] = {}
        self.calls: dict[str, int] = dict.fromkeys(SPECS, 0)

    # --- life of the models ----------------------------------------------------------------

    def follow(self, threads: int, max_mb: int, gpu: bool) -> None:
        """Settings of the user. Another number of threads, or the card: loaded again."""
        with self._lock:
            self.max_mb = max_mb
            if (threads, gpu) != (self.threads, self.gpu):
                self.threads, self.gpu = threads, gpu
                for name in list(self._models):
                    self._drop(name)

    def _get(self, name: str) -> Loaded:
        if (found := self._models.get(name)) is None:
            spec = SPECS[name]
            self._make_room(spec, keep=name)
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = self.threads
            options.enable_cpu_mem_arena = False  # memory given back between two batches
            options.log_severity_level = 3
            # Measured on a loaded machine: same speed, 28 % less processor than waiting awake.
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
            path = FOLDER / spec.file
            if not path.exists():
                if not spec.fallback:
                    raise FileNotFoundError(f"{path}: run `python -m synoesis.ops models`")
                log.warning("%s: light copy absent, published version used", name)
                path = _snapshot(spec.repo, spec.fallback)
            session = ort.InferenceSession(str(path), options, providers=self._providers())
            found = Loaded(session, {i.name for i in session.get_inputs()})
            self._models[name] = found
        found.used = time.monotonic()
        self.calls[name] += 1
        return found

    def _providers(self) -> list[str]:
        import onnxruntime as ort

        cuda = self.gpu and "CUDAExecutionProvider" in ort.get_available_providers()
        return [*(["CUDAExecutionProvider"] if cuda else []), "CPUExecutionProvider"]

    def _tokenizer(self, family: str) -> Any:
        if family not in self._tokenizers:
            from tokenizers import Tokenizer

            spec = next(s for s in SPECS.values() if s.family == family)
            path = _snapshot(spec.tokenizer_repo, "tokenizer.json")
            self._tokenizers[family] = Tokenizer.from_file(str(path))
        return self._tokenizers[family]

    def _make_room(self, spec: Spec, keep: str) -> None:
        """Free the models unused for longest before the total passes the limit."""
        for name in sorted(self._models, key=lambda n: self._models[n].used):
            if self.memory_mb() + spec.need_mb <= self.max_mb:
                return
            if name != keep:
                self._drop(name)

    def _drop(self, name: str) -> None:
        self._models.pop(name, None)
        used = {SPECS[n].family for n in self._models}
        for family in [f for f in self._tokenizers if f not in used]:
            del self._tokenizers[family]
        gc.collect()

    def free(self) -> None:
        with self._lock:
            for name in list(self._models):
                self._drop(name)

    def sweep(self, now: float | None = None) -> list[str]:
        """Free what has not been used for a while."""
        now = time.monotonic() if now is None else now
        with self._lock:
            idle = [n for n, m in self._models.items() if now - m.used > self.idle_s]
            for name in idle:
                self._drop(name)
        return idle

    @staticmethod
    def memory_mb() -> int:
        return int(psutil.Process().memory_info().rss / 1e6)

    def state(self) -> dict[str, Any]:
        return {
            "loaded": sorted(self._models), "calls": dict(self.calls),
            "memory_mb": self.memory_mb(), "threads": self.threads, "gpu": self.gpu,
            "max_mb": self.max_mb, "idle_s": self.idle_s,
        }  # fmt: skip

    # --- services -----------------------------------------------------------------

    def _run(self, name: str, inputs: list[Any], length: int) -> tuple[np.ndarray, np.ndarray]:
        model, family = self._get(name), SPECS[name].family
        tokenizer = self._tokenizer(family)
        tokenizer.enable_truncation(length)
        pad = {"pad_id": 1, "pad_token": "<pad>"} if family == "xlmr" else {"pad_id": 0}
        tokenizer.enable_padding(**pad)
        encoded = tokenizer.encode_batch(inputs)
        ids = np.array([e.ids for e in encoded], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        out = model.session.run(None, {k: v for k, v in feed.items() if k in model.inputs})
        return out[0], mask

    def _by_length(
        self, sizes: Sequence[int], batch: int, run: Callable[[list[int]], Sequence[Any]]
    ) -> list[Any]:
        """Texts of one length together: little padding."""
        order = sorted(range(len(sizes)), key=lambda i: sizes[i])
        out: list[Any] = [None] * len(sizes)
        for start in range(0, len(order), batch):
            chosen = order[start : start + batch]
            for index, value in zip(chosen, run(chosen), strict=True):
                out[index] = value
        return out

    def embed(self, texts: list[str]) -> list[list[float]]:
        def run(chosen: list[int]) -> list[list[float]]:
            with self._lock:
                hidden, mask = self._run("embed", [texts[i] for i in chosen], 128)
            weights = mask[..., None].astype(np.float32)
            mean = (hidden * weights).sum(1) / np.maximum(weights.sum(1), 1e-9)
            unit = mean / np.maximum(np.linalg.norm(mean, axis=1, keepdims=True), 1e-9)
            return list(unit.astype(np.float32).tolist())

        return self._by_length([len(t) for t in texts], 16, run)

    def rerank(self, query: str, texts: list[str], length: int = 192) -> list[float]:
        def run(chosen: list[int]) -> list[float]:
            with self._lock:
                logits, _ = self._run(
                    "rerank", [(query, texts[i][: 5 * length]) for i in chosen], length
                )
            return [float(v) for v in logits[:, 0]]

        return self._by_length([len(t) for t in texts], 8, run)

    def nli(self, pairs: list[tuple[str, str]]) -> list[dict[str, float]]:
        def run(chosen: list[int]) -> list[dict[str, float]]:
            inputs = [(pairs[i][0][:1000], pairs[i][1][:1000]) for i in chosen]
            with self._lock:
                logits, _ = self._run("nli", inputs, 512)
            weights = np.exp(logits - logits.max(axis=1, keepdims=True))
            shares = weights / weights.sum(axis=1, keepdims=True)
            return [dict(zip(NLI_LABELS, map(float, row), strict=True)) for row in shares]

        return self._by_length([len(a) + len(b) for a, b in pairs], 4, run)

    def guard(self, texts: list[str]) -> list[float]:
        """Probability that each text tries to give orders to a model."""

        def run(chosen: list[int]) -> list[float]:
            with self._lock:
                logits, _ = self._run("guard", [texts[i] for i in chosen], 512)
            weights = np.exp(logits - logits.max(axis=1, keepdims=True))
            return [float(v) for v in weights[:, 1] / weights.sum(axis=1)]

        return self._by_length([len(t) for t in texts], 4, run)

    def ner(self, texts: list[str], labels: list[str], threshold: float) -> list[list[Any]]:
        """For each text: [start, end, label, score] in characters, without overlap."""

        def run(chosen: list[int]) -> list[list[Any]]:
            with self._lock:
                return self._entities([texts[i] for i in chosen], labels, threshold)

        return self._by_length([len(t) for t in texts], 4, run)

    def _entities(self, texts: list[str], labels: list[str], threshold: float) -> list[list[Any]]:
        words = [[(m.start(), m.end()) for m in _WORD.finditer(t)][:MAX_WORDS] for t in texts]
        prompt = [part for label in labels for part in (ENT, label)] + [SEP]
        size = max((len(w) for w in words), default=0)
        if size == 0:
            return [[] for _ in texts]
        model, tokenizer = self._get("ner"), self._tokenizer("mdeberta")
        tokenizer.no_truncation()
        tokenizer.enable_padding(pad_id=0)
        rows = [prompt + [t[a:b] for a, b in w] for t, w in zip(texts, words, strict=True)]
        encoded = tokenizer.encode_batch(rows, is_pretokenized=True)
        places = np.zeros((len(texts), len(encoded[0].ids)), dtype=np.int64)
        for row, item in enumerate(encoded):
            last = None
            for column, word in enumerate(item.word_ids):
                if word is not None and word != last and word >= len(prompt):
                    places[row, column] = word - len(prompt) + 1
                last = word
        starts = np.repeat(np.arange(size), MAX_WIDTH)
        ends = starts + np.tile(np.arange(MAX_WIDTH), size)
        lengths = np.array([[len(w)] for w in words], dtype=np.int64)
        feed = {
            "input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
            "attention_mask": np.array([e.attention_mask for e in encoded], dtype=np.int64),
            "words_mask": places,
            "text_lengths": lengths,
            "span_idx": np.tile(np.stack([starts, ends], axis=1), (len(texts), 1, 1)),
            "span_mask": ends[None, :] < lengths,
        }
        logits = model.session.run(["logits"], feed)[0]
        cut = math.log(threshold / (1 - threshold))
        out: list[list[Any]] = []
        for row, spans in enumerate(words):
            found = [
                (float(logits[row, s, w, c]), int(s), int(s + w), int(c))
                for s, w, c in np.argwhere(logits[row] > cut)
                if s + w < len(spans)
            ]
            kept: list[tuple[float, int, int, int]] = []
            for item in sorted(found, reverse=True):
                if all(item[2] < k[1] or item[1] > k[2] for k in kept):
                    kept.append(item)
            out.append(
                [
                    [spans[s][0], spans[e][1], labels[c], 1 / (1 + math.exp(-score))]
                    for score, s, e, c in sorted(kept, key=lambda k: k[1])
                ]
            )
        return out
