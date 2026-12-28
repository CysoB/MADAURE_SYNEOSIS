"""Entity linking to Wikidata.

Candidates come from `wbsearchentities` (descriptive User-Agent, <= 1 request/s, results
cached in Postgres). Each candidate is scored on name agreement and on the similarity
between the mention's context and the candidate's label + description; below the
threshold the entity stays local (no QID).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
import numpy as np
from sqlalchemy.orm import Session

from synoesis.core.geo import detect_countries
from synoesis.core.models import WikidataCache
from synoesis.enrich.text import norm_name
from synoesis.processing.embeddings import Embedder

log = logging.getLogger(__name__)
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
NAME_WEIGHT = 0.35
COUNTRY_WEIGHT = 0.08
_NEVER = re.compile(r"(?!)")
_WORKS = (
    r"\b(?:album|song|single|film|movie|novel|book|painting|tv series|episode|video game|chanson|roman|"
    r"série|jeu vidéo|genus|species|genre de|espèce|asteroid|astéroïde|disambiguation|homonymie|"
    r"given name|family name|surname|prénom|patronyme|scientific article|article scientifique|gene|protein)\b|"
    r"أغنية|فيلم|رواية|صفحة توضيح|اسم عائلة|اسم شخصي"
)
# Descriptions that cannot belong to an entity of this type.
_WRONG_KIND = {
    "person": re.compile(
        _WORKS + r"|\b(?:city|town|village|commune|river|company|organi[sz]ation|ville|rivière|entreprise|"
        r"organisation|district|political party|parti politique)\b", re.I
    ),
    "organization": re.compile(_WORKS + r"|\b(?:river|mountain|rivière|montagne|born \d{4}|né en)\b", re.I),
    "armed_group": re.compile(_WORKS + r"|\b(?:river|company|entreprise|city|ville|born \d{4}|né en)\b", re.I),
    "facility": re.compile(_WORKS, re.I),
}  # fmt: skip


@dataclass(frozen=True)
class Candidate:
    qid: str
    label: str
    description: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class LinkResult:
    qid: str | None
    name: str
    description: str | None
    confidence: float


class CandidateSearch(Protocol):
    def search(self, text: str, language: str) -> list[Candidate]: ...


class WikidataClient:
    def __init__(
        self,
        user_agent: str,
        min_interval_s: float = 1.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.http = httpx.Client(
            headers={"User-Agent": user_agent}, timeout=15.0, transport=transport
        )
        self.min_interval_s = min_interval_s
        self._sleep = sleep
        self._last = 0.0
        self.requests = 0

    def search(self, text: str, language: str) -> list[Candidate]:
        delay = self._last + self.min_interval_s - time.monotonic()
        if delay > 0:
            self._sleep(delay)
        self._last = time.monotonic()
        self.requests += 1
        response = self.http.get(
            WIKIDATA_API,
            params={
                "action": "wbsearchentities",
                "search": text[:100],
                "language": language,
                "uselang": language,
                "type": "item",
                "limit": 7,
                "format": "json",
            },
        )
        response.raise_for_status()
        return [
            Candidate(
                qid=item["id"],
                label=item.get("label")
                or item.get("display", {}).get("label", {}).get("value", ""),
                description=item.get("description") or "",
                aliases=tuple(item.get("aliases") or ()),
            )
            for item in response.json().get("search", [])
        ]


class NotKnownYetError(LookupError):
    """No answer kept for this name: it is looked for later (`link_queue`)."""


class CachedSearch:
    """Postgres cache in front of any search (one row per language + normalized text)."""

    def __init__(self, session: Session, inner: CandidateSearch | None) -> None:
        self.session = session
        self.inner = inner

    def search(self, text: str, language: str) -> list[Candidate]:
        key = f"{language}|{norm_name(text)}"[:300]
        row = self.session.get(WikidataCache, key)
        if row is not None:
            return [_candidate(c) for c in row.payload]
        if self.inner is None:
            raise NotKnownYetError(key)
        candidates = self.inner.search(text, language)
        self.session.add(WikidataCache(key=key, payload=[c.__dict__ for c in candidates]))
        self.session.flush()
        return candidates


def _candidate(data: dict[str, Any]) -> Candidate:
    return Candidate(data["qid"], data["label"], data["description"], tuple(data["aliases"]))


def _cosine(a: list[float], b: list[float]) -> float:
    va, vb = np.asarray(a), np.asarray(b)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    return float(va @ vb / denom) if denom else 0.0


class EntityLinker:
    MAX_CACHED_VECTORS = 20_000

    def __init__(self, search: CandidateSearch, embedder: Embedder, threshold: float) -> None:
        self.search = search
        self.embedder = embedder
        self.threshold = threshold
        self._vectors: dict[str, list[float]] = {}  # candidate descriptions recur across runs

    def _embed(self, context: str, descriptions: list[str]) -> list[list[float]]:
        """One encoder call per mention: the context plus descriptions not seen before."""
        missing = [d for d in dict.fromkeys(descriptions) if d not in self._vectors]
        fresh = self.embedder.embed([context, *missing])
        if len(self._vectors) > self.MAX_CACHED_VECTORS:
            self._vectors.clear()
        self._vectors.update(zip(missing, fresh[1:], strict=True))
        return [fresh[0], *(self._vectors[d] for d in descriptions)]

    def link(
        self,
        mention: str,
        context: str,
        language: str,
        label: str | None = None,
        countries: Sequence[str] = (),
    ) -> LinkResult:
        """`label` is the type given by the entity model, `countries` those of the document."""
        candidates = [
            c
            for c in self.search.search(mention, language)
            if c.description and not _WRONG_KIND.get(label or "", _NEVER).search(c.description)
        ]
        if not candidates:
            return LinkResult(None, mention, None, 0.0)
        vectors = self._embed(context, [f"{c.label}: {c.description}" for c in candidates])
        target = norm_name(mention)
        scored = []
        for candidate, vector in zip(candidates, vectors[1:], strict=True):
            names = {norm_name(candidate.label), *(norm_name(a) for a in candidate.aliases)}
            name_score = 1.0 if target in names else 0.5 if any(target in n for n in names) else 0
            context_score = max(0.0, _cosine(vectors[0], vector))
            score = NAME_WEIGHT * name_score + (1 - NAME_WEIGHT) * context_score
            if countries:
                named = detect_countries(candidate.description)
                if named:  # "politician from Ghana" in a document about Algeria: unlikely
                    score += COUNTRY_WEIGHT if set(named) & set(countries) else -COUNTRY_WEIGHT
            scored.append((score, candidate))
        score, best = max(scored, key=lambda item: item[0])
        if score < self.threshold:
            return LinkResult(None, mention, None, round(score, 3))
        return LinkResult(best.qid, best.label or mention, best.description, round(score, 3))
