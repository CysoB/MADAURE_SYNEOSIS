"""Answers kept for the next identical question.

Exact level: same way of answering, same countries, actors, absolute dates, language, filters
and versions, same words. Semantic level: other words, everything else identical; the guards
below must agree and the closeness pass a limit set on the suite `cache`, where no trap pair
may give a wrong answer. An answer is kept only after the verifier, never when it abstains,
is degraded, or rests on private content. It leaves when one of its proofs changes, and is
always shown with the time it was computed."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from synoesis.agents.flows import CJK_EMPTY, EMPTY
from synoesis.core.config import Settings
from synoesis.core.geo import without_countries
from synoesis.processing.language import detect_language

log = logging.getLogger(__name__)
CODE_VERSION = "a2"  # raise it when the same question must be answered anew
PREFIX = "synoesis:answers:"
# Least cosine between two questions whose guards agree. Set on the `cache` suite (D110).
SAME = 0.93
CHANGED_S = 3600  # longer than any answer takes to be written
CACHED_FLOWS = ("research",)  # numbers and states are read again: they cost no token
PRIVATE_CHANNELS = ("imap", "newsletter", "manual", "upload")

OPPOSITES = [
    ("supprim", "restaur"), ("delete", "restore"), ("activer", "désactiver"), ("enable", "disable"),
    ("augment", "diminu"), ("increase", "decrease"), ("hausse", "baisse"), ("rise", "fall"),
    ("avant", "après"), ("before", "after"), ("avec", "sans"), ("with", "without"),
    ("victoire", "défaite"), ("import", "export"), ("ouvert", "ferm"), ("open", "clos"),
    ("pour ", "contre "), ("arriv", "part"), ("accept", "refus"), ("nord", "sud"),
    ("north", "south"), ("est ", "ouest "), ("زياده", "انخفاض"), ("قبل", "بعد"),
]  # fmt: skip
NEGATION = re.compile(
    r"\b(ne|n'|pas|non|sans|never|not|no|n't|sin|nicht|kein\w*|не|нет|لا|لم|لن|ليس)\b", re.I
)
NUMBERS = re.compile(r"\d+(?:[.,]\d+)?")
ASKED = [  # what kind of answer is wanted: a date is not a place
    ("who", r"\b(qui|who|whom|quién|wer|кто|من)\b|谁|誰|누구"),
    ("when", r"\b(quand|when|cuándo|wann|когда|متي)\b|何时|什么时候|いつ|언제"),
    ("where", r"\b(où|where|dónde|wo|где|اين)\b|哪里|どこ|어디"),
    ("why", r"\b(pourquoi|why|por qué|warum|почему|لماذا)\b|为什么|なぜ|왜"),
    ("how_many", r"\b(combien|how (many|much)|cuánt\w+|wie ?viele?|сколько|كم|bilan|toll)\b|多少|何人|몇"),
    ("how", r"\b(comment|how(?! (many|much))|cómo|wie(?! ?viel)|как|كيف)\b|怎么|どう|어떻게"),
]  # fmt: skip
_ASKED = [(name, re.compile(pattern, re.I)) for name, pattern in ASKED]
CORRECTION = re.compile(r"^(non|no)\b|je voulais dire|i meant|plutôt|plutot", re.I)
_QUESTION_WORDS = {
    "quel", "quelle", "quels", "quelles", "que", "quoi", "est", "sont", "ete", "etait", "les", "des",
    "une", "sur", "the", "and", "for", "what", "which", "was", "were", "has", "have", "had", "did",
    "does", "are", "par", "aux", "son", "ses", "leur", "leurs", "ont", "avoir", "etre", "plus", "of",
    "passe", "passent", "situation", "situacion", "happening", "happened", "pasa", "pasando",
    "cual", "cuales", "los", "las", "una", "del", "por", "der", "die", "das", "ist", "sind", "wurde",
}  # fmt: skip


def normalize(question: str) -> str:
    return " ".join(re.sub(r"[^\w\s'’-]", " ", question.casefold()).split())


def _stem(word: str) -> str:
    return word[:5] if len(word) > 5 else word


def subject_words(question: str) -> frozenset[str]:
    """Stems of what the question is about, countries, periods and question words out."""
    rest = CJK_EMPTY.sub(" ", without_countries(question))
    return frozenset(
        _stem(w) for w in re.findall(r"\w+", rest)
        if len(w) > 2 and w not in EMPTY and w not in _QUESTION_WORDS and not w.isdigit()
    )  # fmt: skip


def _proper(question: str) -> set[str]:
    """Words with a capital inside the sentence: names, in the scripts that have capitals."""
    words = re.findall(r"[^\W\d_][\w-]+", question)
    return {w.casefold() for w in words[1:] if w[0].isupper()}


def compatible(left: str, right: str) -> bool:
    """May one answer serve both? Any doubt says no: a miss costs tokens, an error costs trust."""
    a, b = left.casefold(), right.casefold()
    if sorted(NUMBERS.findall(a)) != sorted(NUMBERS.findall(b)):
        return False
    if bool(NEGATION.search(a)) != bool(NEGATION.search(b)):
        return False
    if {n for n, p in _ASKED if p.search(a)} != {n for n, p in _ASKED if p.search(b)}:
        return False
    if _proper(left) != _proper(right):
        return False
    for first, second in OPPOSITES:
        if (first in a and second in b and first not in b) or (
            second in a and first in b and second not in b
        ):
            return False
    mine, other = subject_words(left), subject_words(right)
    if not mine and not other:
        return True  # « que se passe-t-il au Mali », the country being the same
    # The subjects must share most of their words: « l'attaque » is not « l'inondation ».
    return bool(mine & other) and len(mine & other) >= 0.6 * min(len(mine), len(other))


def is_correction(question: str) -> bool:
    return bool(CORRECTION.search(question.strip()))


def versions(settings: Settings) -> str:
    """Everything that would write another answer from the same documents."""
    from synoesis import prompts
    from synoesis.agents import verification
    from synoesis.processing import chunking

    parts = [
        CODE_VERSION, settings.embedding_model, chunking.VERSION, *settings.routes()["qa"],
        settings.nli_backend, prompts.version("research"), getattr(verification, "VERSION", ""),
    ]  # fmt: skip
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12]


def _day(value: Any) -> str | None:
    if not value:
        return None
    return value.date().isoformat() if isinstance(value, datetime) else str(value)[:10]


def elements(
    question: str, route: Any, actors: Sequence[str] = (), version: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:  # fmt: skip
    """What must be identical for one answer to serve another question. « Hier » becomes a
    date: asked tomorrow, the same words are another question."""
    f = route.filters
    today = (now or datetime.now(UTC)).date().isoformat()
    return {
        "flow": route.flow, "intent": route.intent.value if route.intent else None,
        "countries": sorted(f.countries), "actors": sorted(actors),
        "from": _day(f.date_from), "to": _day(f.date_to) or (today if f.date_from else None),
        "language": detect_language(question, None), "languages": sorted(f.languages),
        "sources": sorted(f.source_ids), "probation": f.include_probation,
        "social": f.include_social, "version": version,
    }  # fmt: skip


def time_to_live(found: dict[str, Any], now: datetime | None = None) -> int:
    """Seconds: short for the day in progress, long for a closed period."""
    today = (now or datetime.now(UTC)).date()
    if found["to"] and found["to"] < today.isoformat():
        return 7 * 86_400
    if not found["from"]:
        return 6 * 3600
    days = (today - datetime.fromisoformat(found["from"]).date()).days
    return 30 * 60 if days <= 2 else 2 * 3600 if days <= 7 else 12 * 3600


def cacheable(response: dict[str, Any], channels: Sequence[str] = ()) -> bool:
    if response.get("abstained") or response.get("degraded") or not response.get("claims"):
        return False
    return response.get("flow") in CACHED_FLOWS and not set(channels) & set(PRIVATE_CHANNELS)


def dependencies(response: dict[str, Any], actors: Sequence[str] = ()) -> set[str]:
    out = {f"entity:{a}" for a in actors}
    for source in response.get("sources") or []:
        out |= {f"document:{source['document_id']}", f"source:{source['source_id']}"}
    return out | {f"event:{e['event_id']}" for e in response.get("events") or []}


def cosine(left: Sequence[float], right: Sequence[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    size = sum(a * a for a in left) ** 0.5 * sum(b * b for b in right) ** 0.5
    return dot / size if size else 0.0


def _hash(value: Any) -> str:
    blob = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


class AnswerCache:
    def __init__(self, redis: Any, embed: Callable[[str], list[float]] | None = None) -> None:
        self.redis = redis
        self.embed = embed

    def _bump(self, field: str, by: int = 1) -> None:
        self.redis.hincrby(PREFIX + "metrics", field, by)

    def _served(self, row: dict[str, Any], level: str) -> dict[str, Any]:
        response = {**row["response"], "cache": level}
        usage = response.get("usage") or {}
        self._bump(f"hit_{level}")
        self._bump(
            "tokens_saved", int(usage.get("input_tokens", 0)) + int(usage.get("output_tokens", 0))
        )
        self._bump("ms_saved", int(response.get("latency_ms") or 0))
        return response

    def lookup(self, question: str, found: dict[str, Any]) -> dict[str, Any] | None:
        if found["flow"] not in CACHED_FLOWS or is_correction(question):
            return None
        family = PREFIX + "same:" + _hash(found)
        raw = self.redis.get(PREFIX + "row:" + _hash([found, normalize(question)]))
        if raw:
            return self._served(json.loads(raw), "exact")
        members = self.redis.smembers(family) if self.embed else ()
        near: tuple[float, dict[str, Any]] | None = None
        vector: list[float] | None = None
        for key in members:
            raw = self.redis.get(PREFIX + "row:" + key)
            if not raw:
                self.redis.srem(family, key)
                continue
            row = json.loads(raw)
            if not compatible(question, row["question"]):
                self._bump("guard_refused")
                continue
            assert self.embed is not None
            vector = vector or self.embed(question)
            score = cosine(vector, row.get("vector") or [])
            if score >= SAME and (near is None or score > near[0]):
                near = (score, row)
        if near:
            return self._served(near[1], "semantic")
        self._bump("miss")
        return None

    def store(
        self, question: str, found: dict[str, Any], response: dict[str, Any],
        channels: Sequence[str] = (), since: float | None = None,
    ) -> bool:  # fmt: skip
        """`since`: when its evidence was read. A proof that changed while the answer was being
        written had nothing to drop yet: the answer is checked once kept, then dropped."""
        if not cacheable(response, channels):
            self._bump("not_kept")
            return False
        key, life = _hash([found, normalize(question)]), time_to_live(found)
        family = PREFIX + "same:" + _hash(found)
        needed = sorted(dependencies(response, found["actors"]))
        row = {
            "question": question, "response": response, "needs": needed, "family": family,
            "vector": self.embed(question) if self.embed else None,
        }  # fmt: skip
        pipe = self.redis.pipeline()
        pipe.set(PREFIX + "row:" + key, json.dumps(row, ensure_ascii=False, default=str), ex=life)
        pipe.sadd(family, key)
        pipe.expire(family, life)
        for need in needed:
            pipe.sadd(PREFIX + "needs:" + need, key)
            pipe.expire(PREFIX + "needs:" + need, int(timedelta(days=8).total_seconds()))
        pipe.execute()
        if since is not None and self._changed_since(needed, since):
            self._drop([key])
            return False
        self._bump("stored")
        return True

    def _changed_since(self, needed: Sequence[str], since: float) -> bool:
        marks = (self.redis.get(PREFIX + "changed:" + need) for need in ["all", *needed])
        return any(mark is not None and float(mark) >= since for mark in marks)

    def _mark(self, what: str) -> None:
        self.redis.set(PREFIX + "changed:" + what, repr(time.time()), ex=CHANGED_S)

    def _drop(self, keys: Sequence[str]) -> int:
        gone = sum(self.redis.delete(PREFIX + "row:" + key) for key in keys)
        if gone:
            self._bump("invalidated", gone)
        return gone

    def invalidate(self, kind: str, identifier: str) -> int:
        """One of its proofs changed: the answer is written again at the next question."""
        self._mark(f"{kind}:{identifier}")  # before the reading: see `store`
        index = f"{PREFIX}needs:{kind}:{identifier}"
        keys = self.redis.smembers(index)
        if not keys:
            return 0
        self.redis.delete(index)
        return self._drop(sorted(keys))

    def forget(self, question: str, found: dict[str, Any]) -> None:
        self._drop([_hash([found, normalize(question)])])

    def clear(self) -> int:
        self._mark("all")
        start = PREFIX + "row:"
        return self._drop([k.removeprefix(start) for k in self.redis.scan_iter(start + "*", 500)])

    def metrics(self) -> dict[str, int]:
        raw = self.redis.hgetall(PREFIX + "metrics") or {}
        return {key: int(value) for key, value in raw.items()}
