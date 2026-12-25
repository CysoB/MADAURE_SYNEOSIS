"""Small quantised encoders run by ONNX Runtime: a fraction of the memory PyTorch needs."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import numpy as np


class OnnxModel:
    """Tokenizer and session of a Hugging Face repository, loaded on first use."""

    def __init__(self, repo: str, pattern: str = "onnx/model_qint8_avx512_vnni.onnx") -> None:
        self.repo, self.pattern = repo, pattern
        self._lock = threading.Lock()
        self._session: Any = None
        self._tokenizer: Any = None

    def _load(self) -> None:
        with self._lock:
            if self._session is not None:
                return
            import onnxruntime as ort
            from huggingface_hub import snapshot_download
            from tokenizers import Tokenizer

            wanted = [self.pattern, "tokenizer.json"]
            try:
                folder = snapshot_download(self.repo, allow_patterns=wanted, local_files_only=True)
            except Exception:
                folder = snapshot_download(self.repo, allow_patterns=wanted)
            options = ort.SessionOptions()
            options.intra_op_num_threads = 4
            options.enable_cpu_mem_arena = False  # memory given back between two batches
            self._tokenizer = Tokenizer.from_file(str(Path(folder) / "tokenizer.json"))
            self._session = ort.InferenceSession(
                str(Path(folder) / self.pattern), options, providers=["CPUExecutionProvider"]
            )

    def run(self, inputs: list[Any], max_length: int) -> tuple[np.ndarray, np.ndarray]:
        """(first output, attention mask) for texts, or pairs of texts."""
        self._load()
        with self._lock:
            self._tokenizer.enable_truncation(max_length)
            self._tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
            encoded = self._tokenizer.encode_batch(inputs)
        ids = np.array([e.ids for e in encoded], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        names = {i.name for i in self._session.get_inputs()}
        return self._session.run(None, {k: v for k, v in feed.items() if k in names})[0], mask
