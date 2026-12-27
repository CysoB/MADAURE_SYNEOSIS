"""Hot exact cache and cold semantic candidates for validated QA answers.

A cold hit is never returned from an embedding score alone. Critical parameters
(countries, dates, amounts, negation, action polarity) must be compatible.
The cross-encoder is used only for the cold band, and only when reranking is enabled.
If the reranker is off, a cold candidate is not reused.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

from synoesis.core.geo import detect_countries

HOT = 0.96
COLD = 0.85
PROMPT_VERSION = "qa-v4"
PREFIX = "synoesis:qa-cache:"

OPPOSITES = [
    ("supprimer", "restaurer"),
    ("delete", "restore"),
    ("activer", "désactiver"),
    ("activer", "desactiver"),
    ("enable", "disable"),
    ("augmenter", "diminuer"),
    ("increase", "decrease"),
    ("avant", "après"),
    ("avant", "apres"),
    ("before", "after"),
    ("avec", "sans"),
    ("with", "without"),
]
NEGATION = re.compile(r"\b(ne|pas|non|sans|never|not|no)\b", re.I)
DATE = re.compile(r"\b(20\d{2}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/20\d{2})\b")
AMOUNT = re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:%|millions?|milliards?|euros?|dollars?)\b", re.I)
FRESH = re.compile(r"\b(aujourd|recent|récent|dernier|semaine|mois|now|today|latest)\b", re.I)
CORRECTION = re.compile(r"^(non|no)\b|je voulais dire|i meant|plutôt|plutot", re.I)


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question.casefold()).strip()


def params(question: str) -> dict[str, Any]:
    folded = question.casefold()
    polarity = []
    for left, right in OPPOSITES:
        if left in folded:
            polarity.append(left)
        if right in folded:
            polarity.append(right)
    return {
        "countries": detect_countries(question),
        "dates": DATE.findall(question),
        "amounts": [item.casefold() for item in AMOUNT.findall(question)],
        "negation": bool(NEGATION.search(question)),
        "polarity": polarity,
        "fresh": bool(FRESH.search(question)),
    }


def compatible(left: str, right: str) -> bool:
    a, b = params(left), params(right)
    if a["countries"] and b["countries"] and set(a["countries"]) != set(b["countries"]):
        return False
    if a["dates"] != b["dates"] and (a["dates"] or b["dates"]):
        return False
    if a["amounts"] != b["amounts"] and (a["amounts"] or b["amounts"]):
        return False
    if a["negation"] != b["negation"]:
        return False
    if set(a["polarity"]) != set(b["polarity"]):
        return False
    folded_left, folded_right = left.casefold(), right.casefold()
    for first, second in OPPOSITES:
        if (first in folded_left and second in folded_right) or (
            second in folded_left and first in folded_right
        ):
            return False
    return True


def is_correction(question: str) -> bool:
    return bool(CORRECTION.search(question.strip()))


def cache_key(question: str, context: dict[str, Any] | None) -> str:
    blob = json.dumps(
        {"q": normalize(question), "c": context or {}, "v": PROMPT_VERSION}, sort_keys=True
    )
    return PREFIX + hashlib.sha256(blob.encode()).hexdigest()


def cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    na = sum(a * a for a in left) ** 0.5
    nb = sum(b * b for b in right) ** 0.5
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


class AnswerCache:
    def __init__(self, redis: Any, embed: Any | None = None, rerank: Any | None = None) -> None:
        self.redis = redis
        self.embed = embed
        self.rerank = rerank

    def _bump(self, field: str) -> None:
        self.redis.hincrby(PREFIX + "metrics", field, 1)

    def lookup(
        self, question: str, context: dict[str, Any] | None, corpus_stamp: str
    ) -> dict[str, Any] | None:
        if is_correction(question):
            self._bump("correction_bypass")
            return None
        exact = self.redis.get(cache_key(question, context))
        if exact:
            row = json.loads(exact)
            if row.get("version") == PROMPT_VERSION and self._fresh(question, row, corpus_stamp):
                self._bump("hot_hit")
                row["cache"] = "hot"
                return row
        self._bump("hot_miss")
        if self.embed is None:
            return None
        vector = self.embed(question)
        best: tuple[float, dict[str, Any]] | None = None
        for key in self.redis.scan_iter(PREFIX + "vec:*", count=50):
            raw = self.redis.get(key)
            if not raw:
                continue
            row = json.loads(raw)
            score = cosine(vector, row.get("vector") or [])
            if best is None or score > best[0]:
                best = (score, row)
        if best is None:
            return None
        score, row = best
        if (
            score >= HOT
            and compatible(question, row.get("question") or "")
            and row.get("version") == PROMPT_VERSION
            and self._fresh(question, row, corpus_stamp)
        ):
            self._bump("hot_near_hit")
            row["cache"] = "hot"
            row["similarity"] = round(score, 3)
            return row
        if COLD <= score < HOT:
            self._bump("cold_candidate")
            if not compatible(question, row.get("question") or ""):
                self._bump("cold_rejected_params")
                return None
            if self.rerank is None:
                self._bump("cold_rejected_no_rerank")
                return None
            verdict = self.rerank(question, row.get("question") or "")
            if not verdict:
                self._bump("cold_rejected_rerank")
                return None
            if row.get("version") == PROMPT_VERSION and self._fresh(question, row, corpus_stamp):
                self._bump("cold_hit")
                row["cache"] = "cold"
                row["similarity"] = round(score, 3)
                return row
        return None

    def _fresh(self, question: str, row: dict[str, Any], corpus_stamp: str) -> bool:
        if not params(question)["fresh"]:
            return True
        return row.get("corpus_stamp") == corpus_stamp

    def store(
        self,
        question: str,
        context: dict[str, Any] | None,
        response: dict[str, Any],
        corpus_stamp: str,
    ) -> None:
        if response.get("abstained"):
            return
        row = {
            "question": question,
            "response": response,
            "version": PROMPT_VERSION,
            "corpus_stamp": corpus_stamp,
            "stored_at": datetime.now(UTC).isoformat(),
        }
        ttl = 6 * 3600 if params(question)["fresh"] else 7 * 24 * 3600
        self.redis.set(cache_key(question, context), json.dumps(row), ex=ttl)
        if self.embed is not None:
            row["vector"] = self.embed(question)
            self.redis.set(PREFIX + "vec:" + cache_key(question, context), json.dumps(row), ex=ttl)
        self._bump("stored")

    def reject(self, question: str, cached_question: str) -> None:
        self.redis.sadd(
            PREFIX + "negative", json.dumps({"asked": question, "cached": cached_question})
        )
        self.redis.delete(cache_key(question, None))
        self._bump("invalidated")

    def metrics(self) -> dict[str, int]:
        raw = self.redis.hgetall(PREFIX + "metrics") or {}
        return {key: int(value) for key, value in raw.items()}
