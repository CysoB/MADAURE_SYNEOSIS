"""Service wiring for the API (built lazily: the embedding model is heavy)."""

from __future__ import annotations

from functools import lru_cache

from synoesis.agents.evidence import EventEvidence, event_index
from synoesis.agents.graph import QAService
from synoesis.agents.t1_research import ResearchAgent
from synoesis.core.config import Settings, get_settings
from synoesis.core.db import session_scope
from synoesis.llm.budgets import Budget
from synoesis.llm.provider import build_provider
from synoesis.llm.usage import sql_recorder
from synoesis.processing.embeddings import embedder_from_settings
from synoesis.projections.weaviate_sync import connect_weaviate, ensure_collection
from synoesis.retrieval.hybrid_search import (
    Retriever,
    SearchFilters,
    WeaviateSearcher,
    allowed_sources,
)
from synoesis.retrieval.rerank import build_reranker


def _source_policy(filters: SearchFilters) -> list[str]:
    with session_scope(readonly=True) as session:
        return allowed_sources(session, filters)


def _event_lookup(chunk_ids: list[str]) -> dict[str, EventEvidence]:
    with session_scope(readonly=True) as session:
        return event_index(session, chunk_ids)


def build_qa_service(settings: Settings) -> QAService:
    client = connect_weaviate(settings)
    ensure_collection(client, settings.weaviate_collection)
    retriever = Retriever(
        searcher=WeaviateSearcher(
            client.collections.get(settings.weaviate_collection), settings.hybrid_alpha
        ),
        embedder=embedder_from_settings(settings),
        reranker=build_reranker(settings.rerank_enabled, settings.rerank_model),
        source_policy=_source_policy,
        k=settings.retrieval_k,
        context_k=settings.context_k,
        max_per_origin=settings.max_chunks_per_origin,
    )
    agent = ResearchAgent(retriever, build_provider(settings, sql_recorder()))
    return QAService(
        agent,
        readonly_session=lambda: session_scope(readonly=True),
        budget_factory=lambda: Budget(
            settings.t1_max_tokens, settings.t1_max_calls, settings.t1_max_seconds
        ),
        event_lookup=_event_lookup,
    )


@lru_cache(maxsize=1)
def get_qa_service() -> QAService:
    return build_qa_service(get_settings())
