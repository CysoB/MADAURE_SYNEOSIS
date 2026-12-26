"""Hybrid retrieval (BM25 + vector) with metadata filters, optional reranking and a cap on
chunks per origin. Injection-suspected chunks are never returned; probation sources are
excluded unless explicitly requested."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from weaviate.classes.query import Filter, MetadataQuery

from synoesis.core.models import Source
from synoesis.ingest.core.models import SourceStatus
from synoesis.ingest.core.sheet import NOT_EVIDENCE_KINDS, SOCIAL_KINDS
from synoesis.processing.embeddings import Embedder
from synoesis.processing.language import detect_language
from synoesis.processing.segment import index_terms, script_language
from synoesis.retrieval.diversity import limit_per_origin, without_copies
from synoesis.retrieval.rerank import Reranker


class SearchFilters(BaseModel):
    date_from: datetime | None = None
    date_to: datetime | None = None
    countries: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    include_probation: bool = False
    # Posts are never evidence: they only come back when the analyst asks for them.
    include_social: bool = False


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    text: str
    title: str
    url: str
    source_id: str
    origin_cluster_id: str
    reliability: str
    language: str
    countries: list[str]
    ref_date: datetime | None
    published_at: datetime | None
    event_time: datetime | None
    score: float = 0.0
    injection_suspected: bool = False
    channel: str = ""

    @property
    def social(self) -> bool:
        return self.channel in SOCIAL_KINDS


class ChunkSearcher(Protocol):
    def search(
        self,
        query: str,
        vector: list[float],
        filters: SearchFilters,
        allowed_sources: list[str],
        limit: int,
    ) -> list[RetrievedChunk]: ...


def allowed_sources(session: Session, filters: SearchFilters) -> list[str]:
    statuses = [SourceStatus.active, SourceStatus.degraded]
    if filters.include_probation:
        statuses.append(SourceStatus.probation)
    query = select(Source.id).where(
        Source.status.in_([s.value for s in statuses]),
        Source.kind.not_in(NOT_EVIDENCE_KINDS),  # a coverage signal is never evidence
    )
    if not filters.include_social:
        query = query.where(Source.kind.not_in(SOCIAL_KINDS))
    if filters.source_ids:
        query = query.where(Source.id.in_(filters.source_ids))
    return list(session.scalars(query))


class WeaviateSearcher:
    def __init__(
        self, collection: Any, alpha: float, by_language: dict[str, float] | None = None
    ) -> None:
        self.collection = collection
        self.alpha = alpha
        self.by_language = by_language or {}

    def _alpha(self, query: str) -> float:
        language = script_language(query) or detect_language(query, None)
        return self.by_language.get(language or "", self.alpha)

    @staticmethod
    def build_filter(filters: SearchFilters, sources: list[str]) -> Any:
        clauses = [
            Filter.by_property("injection_suspected").equal(False),
            Filter.by_property("source_id").contains_any(sources),
        ]
        if filters.date_from:
            clauses.append(Filter.by_property("ref_date").greater_or_equal(filters.date_from))
        if filters.date_to:
            clauses.append(Filter.by_property("ref_date").less_or_equal(filters.date_to))
        if filters.countries:
            clauses.append(Filter.by_property("countries").contains_any(filters.countries))
        if filters.languages:
            wanted = set(filters.languages) | ({"zh-hant"} if "zh" in filters.languages else set())
            clauses.append(
                Filter.any_of(
                    [Filter.by_property("language").equal(lang) for lang in sorted(wanted)]
                )
            )
        return Filter.all_of(clauses)

    def search(
        self,
        query: str,
        vector: list[float],
        filters: SearchFilters,
        allowed_sources: list[str],
        limit: int,
    ) -> list[RetrievedChunk]:
        response = self.collection.query.hybrid(
            query=f"{query} {index_terms(query)}".strip(),
            vector=vector,
            alpha=self._alpha(query),
            limit=limit,
            filters=self.build_filter(filters, allowed_sources),
            return_metadata=MetadataQuery(score=True),
        )
        out = []
        for obj in response.objects:
            p = obj.properties
            out.append(
                RetrievedChunk(
                    chunk_id=str(obj.uuid),
                    document_id=p["document_id"],
                    text=p["text"],
                    title=p["title"],
                    url=p["url"],
                    source_id=p["source_id"],
                    origin_cluster_id=p["origin_cluster_id"],
                    reliability=p.get("reliability") or "F",
                    language=p.get("language") or "und",
                    countries=list(p.get("countries") or []),
                    ref_date=p.get("ref_date"),
                    published_at=p.get("published_at"),
                    event_time=p.get("event_time"),
                    score=float(obj.metadata.score or 0.0),
                    injection_suspected=bool(p.get("injection_suspected")),
                    channel=p.get("channel") or "",
                )
            )
        return out


class Retriever:
    def __init__(
        self,
        searcher: ChunkSearcher,
        embedder: Embedder,
        reranker: Reranker,
        source_policy: Callable[[SearchFilters], list[str]],
        k: int,
        context_k: int,
        max_per_origin: int,
        freshness: float = 0.0,
    ) -> None:
        self.searcher = searcher
        self.embedder = embedder
        self.reranker = reranker
        self.source_policy = source_policy
        self.k = k
        self.context_k = context_k
        self.max_per_origin = max_per_origin
        self.freshness = freshness

    def retrieve(
        self, question: str, filters: SearchFilters, limit: int | None = None
    ) -> list[RetrievedChunk]:
        """`limit`: passages for a reader; by default, those that fit in an answer."""
        wanted = limit or self.context_k
        sources = self.source_policy(filters)
        if not sources:
            return []
        vector = self.embedder.embed([question])[0]
        candidates = self.searcher.search(question, vector, filters, sources, max(self.k, wanted))
        ranked = self.reranker.rerank(question, candidates)
        if self.freshness:
            ranked = _fresh_first(ranked, self.freshness, filters.date_to)
        return limit_per_origin(without_copies(ranked), self.max_per_origin, wanted)


def _fresh_first(
    chunks: list[RetrievedChunk], bonus: float, now: datetime | None
) -> list[RetrievedChunk]:
    """Between two passages of equal value, the recent one. Never enough to pass a better one."""
    now = now or datetime.now(UTC)

    def value(chunk: RetrievedChunk) -> float:
        if chunk.ref_date is None:
            return chunk.score
        age = max(0.0, (now - chunk.ref_date).total_seconds() / 86_400)
        return chunk.score + bonus * 0.5 ** (age / 30)

    return sorted(chunks, key=value, reverse=True)
