"""Queue « Traduction »: draws the headlines a person will judge, then sets the limits of
« à vérifier » from the answers. Nothing changes before a person has answered."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import text

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.eval.schemas import DATASETS, TranslationItem, load_items
from synoesis.processing import mt
from synoesis.processing.translation import digest

LANGUAGES = ("ko", "ja", "zh", "zh-hant")
EACH = 20
CAUGHT, BOTHERED = 0.8, 0.3  # wrong ones to catch at least, right ones to flag at most
LEAST_ANSWERS, LEAST_WRONG = 15, 3
_RECENT = """
select d.title from documents d
where d.language = any(:codes) and d.duplicate_of is null and length(d.title) between 10 and 160
order by d.collected_at desc limit 600
"""
_CODES = {"zh": ["zh"], "zh-hant": ["zh-hant", "zh-tw", "zh-hk"]}


def draw(settings: Settings, directory: Path = DATASETS) -> dict[str, int]:
    """20 headlines per language, half of them « à vérifier ». Judged ones are never redrawn."""
    from synoesis.core.models import Translation
    from synoesis.processing.embeddings import embedder_from_settings

    path = directory / "translations.jsonl"
    kept = load_items("translations", TranslationItem, directory) if path.exists() else []
    kept = [i for i in kept if i.validated]
    engine, embedder = (
        mt.Engine(threads=settings.translate_threads),
        embedder_from_settings(settings),
    )
    items: list[TranslationItem] = list(kept)
    for language in LANGUAGES:
        with session_scope(readonly=True) as session:
            titles = {
                digest(t): t
                for t in session.scalars(text(_RECENT), {"codes": _CODES.get(language, [language])})
            }
            rows = {
                r.text_sha256: (r.text, r.model, r.status, list(r.missing or []))
                for r in session.query(Translation).filter(
                    Translation.text_sha256.in_(titles), Translation.target == "fr",
                    ~Translation.model.contains("gpt"),
                )
            }  # fmt: skip
        already = {i.source for i in kept if i.language == language}
        order = sorted(rows, key=lambda k: hashlib.sha256(k.encode()).hexdigest())
        chosen = []
        for state in ("to_check", "ok"):
            wanted = [k for k in order if rows[k][2] == state and titles[k] not in already]
            chosen += wanted[: max(0, EACH // 2 - sum(
                i.status == state and i.language == language for i in kept))]  # fmt: skip
        if not chosen:
            continue
        sources = [titles[k] for k in chosen]
        parts = [mt.pieces(s) for s in sources]
        steps = mt.route(language, "fr") or []
        _, scores = engine.scored(steps[0][0], [s for p in parts for s in p], language, "en")
        a, b = (np.asarray(embedder.embed(x)) for x in (sources, [rows[k][0] for k in chosen]))
        near = (a * b).sum(1) / (np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1) + 1e-9)
        position = 0
        for n, key in enumerate(chosen):
            body, model, status, missing = rows[key]
            span = scores[position : position + len(parts[n])]
            position += len(parts[n])
            share = sum(r[2] == status for r in rows.values()) / len(rows)
            items.append(TranslationItem(
                id=f"tr-{language}-{key[:8]}", language=language, label_source="none",
                source=sources[n], translation=body, model=model, status=status, missing=missing,
                score=round(min(span), 3), similarity=round(float(near[n]), 3),
                share=round(share, 3),
            ))  # fmt: skip
    engine.close()
    lines = (json.dumps(i.model_dump(), ensure_ascii=False) for i in items)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return {code: sum(i.language == code for i in items) for code in LANGUAGES}


def rates(items: Sequence[TranslationItem], flagged: Sequence[bool]) -> tuple[float, float]:
    """(wrong ones flagged, right ones flagged), each headline counting for its real share."""
    drawn = {s: sum(i.status == s for i in items) for s in ("ok", "to_check")}
    weight = [i.share / drawn[i.status] for i in items]

    def part(wrong: bool) -> float:
        chosen = [n for n, i in enumerate(items) if (i.verdict == "wrong") == wrong]
        total = sum(weight[n] for n in chosen)
        return sum(weight[n] for n in chosen if flagged[n]) / total if total else 0.0

    return part(True), part(False)


def limits(items: Sequence[TranslationItem]) -> dict[str, Any]:
    """The pair of limits that bothers least while catching `CAUGHT` of the wrong ones. A fact
    missing from the translation always keeps its flag."""
    fact = [
        any(m not in (mt.UNSURE, "sens éloigné de l'original") for m in i.missing) for i in items
    ]
    best: tuple[float, float, float, float] | None = None
    for score in sorted({i.score + 1e-3 for i in items} | {-9.0}):
        for near in sorted({i.similarity + 1e-3 for i in items} | {0.0}):
            flags = [
                f or i.score < score or i.similarity < near
                for f, i in zip(fact, items, strict=True)
            ]
            caught, bothered = rates(items, flags)
            if caught >= CAUGHT and (best is None or bothered < best[1]):
                best = (caught, bothered, score, near)
    if best is None:
        return {"reached": False, "reason": "aucune limite n'attrape assez d'erreurs"}
    return {
        "reached": best[1] <= BOTHERED, "caught": round(best[0], 2), "bothered": round(best[1], 2),
        "limits": [round(best[2], 3), round(best[3], 3)],
    }  # fmt: skip


def recalibrate(directory: Path = DATASETS, target: Path = mt.JUDGED) -> dict[str, Any]:
    """One pair of limits per language, as soon as it has enough answers."""
    items = [i for i in load_items("translations", TranslationItem, directory) if i.validated]
    out: dict[str, Any] = {}
    kept = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    for language in LANGUAGES:
        judged = [i for i in items if i.language == language]
        wrong = sum(i.verdict == "wrong" for i in judged)
        now = rates(judged, [i.status == "to_check" for i in judged]) if judged else None
        row: dict[str, Any] = {"answers": len(judged), "wrong": wrong, "today": now}
        if len(judged) < LEAST_ANSWERS or wrong < LEAST_WRONG:
            row["state"] = "réponses insuffisantes : limites actuelles gardées"
        else:
            row |= limits(judged)
            row["state"] = (
                "recalibré" if row["reached"] else "objectif non atteint : limites gardées"
            )
            if row["reached"]:
                kept[language] = row["limits"]
        out[language] = row
    if kept:
        target.write_text(json.dumps(kept, indent=1) + "\n", encoding="utf-8", newline="\n")
    return out
