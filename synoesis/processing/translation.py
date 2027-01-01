"""Local translation service: cache by text, route by language, facts checked by code.

What it returns is always shown with the model, the version and its state. "to_check" means
that a number or a Latin name of the original is missing: the caller then uses the original.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.models import Translation
from synoesis.processing import mt
from synoesis.processing.embeddings import Embedder

log = logging.getLogger(__name__)
_LATIN = re.compile(r"[A-Za-z][A-Za-z0-9&-]{2,}")
_OTHER_SCRIPT = re.compile(r"[\u0400-\u04ff\u0600-\u06ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


@dataclass(frozen=True)
class Rendering:
    text: str
    model: str
    version: str
    status: str
    missing: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        """May a processing step read it in place of the original?"""
        return self.status == "ok"


def digest(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def save_rows(session: Session, rows: list[dict[str, Any]]) -> None:
    """A newer version replaces the old one."""
    statement = insert(Translation).values(rows)
    names = ("source_language", "text", "model", "version", "status", "missing")
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[Translation.text_sha256, Translation.target],
            set_={n: statement.excluded[n] for n in names},
        )
    )


def lookup(session: Session, texts: Iterable[str], target: str) -> dict[str, Rendering]:
    """Translations already made, by original text."""
    keys = {digest(t): t for t in texts if t and t.strip()}
    if not keys:
        return {}
    rows = session.scalars(
        select(Translation).where(Translation.text_sha256.in_(keys), Translation.target == target)
    )
    return {
        keys[r.text_sha256]: Rendering(r.text, r.model, r.version, r.status, list(r.missing or []))
        for r in rows
    }


def _names(text: str) -> list[str]:
    """Latin names inside a text of another script are written the same in the translation."""
    return list(dict.fromkeys(_LATIN.findall(text))) if _OTHER_SCRIPT.search(text) else []


def _engine(settings: Settings) -> mt.Engine:
    from synoesis.flow.settings import current

    flow = current()
    gpu = False
    if flow.gpu:
        import ctranslate2

        gpu = ctranslate2.get_cuda_device_count() > 0
    return mt.Engine(threads=min(settings.translate_threads, flow.cores), gpu=gpu)


class TranslationService:
    def __init__(
        self,
        settings: Settings,
        engine: mt.Engine | None = None,
        embedder: Embedder | None = None,
    ) -> None:
        self.engine = engine or _engine(settings)
        self.embedder = embedder
        self.min_similarity = settings.translate_min_similarity
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            self.engine.close()

    def translate(
        self, session: Session, texts: Sequence[str], source: str | None, target: str
    ) -> dict[str, Rendering]:
        """Texts of one language. Those the models do not cover are absent from the answer."""
        steps = mt.route(source, target)
        wanted = list(dict.fromkeys(t for t in texts if t and t.strip()))
        if steps is None or not wanted:
            return {}
        done = lookup(session, wanted, target)
        todo = [t for t in wanted if t not in done]
        if not todo:
            return done
        parts = [mt.pieces(t) for t in todo]
        current = [s for p in parts for s in p]
        sure = [True] * len(current)  # a doubt on the English step stays on the French one
        with self._lock:
            for name, src, dst in steps:
                if dst == "en":
                    # The English step is kept too: it is the working language of the pipeline.
                    current, sure = self._pass(name, current, src, dst, sure)
                    if target != "en":
                        first = [steps[0]]
                        self._store(session, todo, parts, current, source, "en", first, sure)
                else:
                    current, sure = self._pass(name, current, src, dst, sure)
        return {**done, **self._store(session, todo, parts, current, source, target, steps, sure)}

    def _pass(
        self, name: str, sentences: list[str], source: str, target: str, sure: list[bool]
    ) -> tuple[list[str], list[bool]]:
        out, scores = self.engine.scored(name, sentences, source, target)
        least = mt.limits(source, name)[0]
        return out, [ok and s >= least for ok, s in zip(sure, scores, strict=True)]

    def _far(self, texts: list[str], bodies: list[str], least: float) -> set[int]:
        """Translations whose meaning is far from the original: these models sometimes answer
        a headline with an unrelated, perfectly fluent sentence."""
        if self.embedder is None:
            return set()
        import numpy as np

        a, b = (np.asarray(self.embedder.embed([t[:600] for t in x])) for x in (texts, bodies))
        norm = np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1) + 1e-9
        return set(np.flatnonzero((a * b).sum(axis=1) / norm < least).tolist())

    def _store(
        self,
        session: Session,
        texts: list[str],
        parts: list[list[str]],
        sentences: list[str],
        source: str | None,
        target: str,
        steps: Sequence[tuple[str, str, str]],
        sure: list[bool],
    ) -> dict[str, Rendering]:
        model = " + ".join(s[0] for s in steps)
        out: dict[str, Rendering] = {}
        rows = []
        bodies = []
        position = 0
        doubts = []
        for pieces in parts:
            span = slice(position, position + len(pieces))
            bodies.append(" ".join(sentences[span]).strip())
            # A long text may hold one odd sentence; a headline has only one.
            doubts.append(sum(not ok for ok in sure[span]) * 3 > len(pieces))
            position += len(pieces)
        calibrated = mt.limits(source, steps[0][0])[1]
        far = self._far(texts, bodies, max(self.min_similarity, calibrated))
        for index, (text, body) in enumerate(zip(texts, bodies, strict=True)):
            missing = mt.check(text, body, _names(text))
            if index in far:
                missing.append("sens éloigné de l'original")
            if doubts[index]:
                missing.append(mt.UNSURE)
            status = "to_check" if missing else "ok"
            out[text] = Rendering(body, model, mt.VERSION, status, missing)
            rows.append(
                {
                    "text_sha256": digest(text), "target": target,
                    "source_language": mt.base(source), "text": body, "model": model,
                    "version": mt.VERSION, "status": status, "missing": missing,
                }
            )  # fmt: skip
        unique = list({r["text_sha256"]: r for r in rows}.values())
        for start in range(0, len(unique), 500):
            save_rows(session, unique[start : start + 500])
        return out
