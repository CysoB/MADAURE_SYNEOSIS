"""How the programs reach the models: the shared service, or their own copy without it."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

from synoesis.core.config import get_settings
from synoesis.models.engine import ModelHouse

log = logging.getLogger(__name__)
RETRY_S = 30.0


class ModelsBusy(RuntimeError):
    """No memory on the machine: the work waits, its texts are not at fault."""


MEMORY_WAITS_S = (2.0, 5.0, 10.0)


class Models:
    """Same calls as `ModelHouse`. The service answers; if it is down, a local copy does."""

    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")
        self._http = httpx.Client(timeout=httpx.Timeout(180, connect=1.0), trust_env=False)
        self._local: ModelHouse | None = None
        self._down_until = 0.0
        self._lock = threading.Lock()

    def _ask(self, name: str, body: dict[str, Any]) -> Any:
        if self.url and time.monotonic() >= self._down_until:
            try:
                answer = self._http.post(f"{self.url}/{name}", json=body)
                for pause in MEMORY_WAITS_S:
                    if answer.status_code != 503:
                        break
                    time.sleep(pause)  # the machine lacks memory: others will give some back
                    answer = self._http.post(f"{self.url}/{name}", json=body)
                if answer.status_code == 503:
                    raise ModelsBusy("the machine has no memory left for the models")
                answer.raise_for_status()
                if self._local is not None:
                    self._local = None  # the service is back: the local copy is freed
                return answer.json()
            except httpx.ReadTimeout as exc:  # alive, and very late: no second copy beside it
                raise ModelsBusy("the models do not answer in time") from exc
            except httpx.TransportError:
                self._down_until = time.monotonic() + RETRY_S
                log.warning("model service unreachable: local copy used")
        return None

    def _own(self) -> ModelHouse:
        with self._lock:
            if self._local is None:
                self._local = ModelHouse(get_settings().model_threads)
            return self._local

    def _batches(self, name: str, key: str, values: list[Any], size: int, **more: Any) -> list[Any]:
        out: list[Any] = []
        for start in range(0, len(values), size):
            part = values[start : start + size]
            answer = self._ask(name, {key: part, **more})
            if answer is None:
                args = (more["query"], part) if name == "rerank" else (part,)
                rest = {k: v for k, v in more.items() if k != "query"}
                answer = getattr(self._own(), name)(*args, **rest)
            out += answer
        return out

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self._batches("embed", "texts", texts, 128)

    def rerank(self, query: str, texts: list[str], length: int = 192) -> list[float]:
        return self._batches("rerank", "texts", texts, 128, query=query, length=length)

    def nli(self, pairs: list[tuple[str, str]]) -> list[dict[str, float]]:
        return self._batches("nli", "pairs", pairs, 32)

    def guard(self, texts: list[str]) -> list[float]:
        return self._batches("guard", "texts", texts, 16)

    def ner(self, texts: list[str], labels: list[str], threshold: float) -> list[list[Any]]:
        return self._batches("ner", "texts", texts, 16, labels=labels, threshold=threshold)

    def state(self) -> dict[str, Any] | None:
        try:
            answer = self._http.get(f"{self.url}/state", timeout=2.0)
            answer.raise_for_status()
            return dict(answer.json())
        except httpx.HTTPError:
            return None


@lru_cache(maxsize=1)
def shared_models() -> Models:
    return Models(get_settings().model_service_url)


def ensure_service(folder: Path = Path("var")) -> bool:
    """Start the service if nobody did. A second copy cannot take the port, and stops."""
    settings = get_settings()
    if not settings.model_service_url or shared_models().state() is not None:
        return False
    folder.mkdir(exist_ok=True)
    detached = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # own group, no console
    with (folder / "models.log").open("ab") as out:
        subprocess.Popen(
            [sys.executable, "-m", "synoesis.models.server"],
            stdout=out, stderr=out, stdin=subprocess.DEVNULL, creationflags=detached,
        )  # fmt: skip
    return True
