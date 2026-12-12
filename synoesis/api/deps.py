"""Service wiring for the API (built lazily: the embedding model is heavy)."""

from __future__ import annotations

import uuid
from functools import lru_cache

from sqlalchemy import select

from synoesis.agents.evidence import EventEvidence, event_index
from synoesis.agents.graph import QAService
from synoesis.agents.schemas import QAResponse
from synoesis.agents.t1_research import ResearchAgent
from synoesis.agents.verification import Verifier, verify_t1
from synoesis.core.config import Settings, get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import Chunk
from synoesis.enrich.nli import EntailmentModel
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


@lru_cache(maxsize=1)
def shared_nli() -> EntailmentModel | None:
    """NLI model shared by the T1 light verification and the T2 verifier (loaded once)."""
    settings = get_settings()
    if settings.nli_backend != "transformers":
        return None
    from synoesis.enrich.nli import TransformersNli

    return TransformersNli(settings.nli_model, settings.ner_dtype)


def _chunk_texts(chunk_ids: list[str]) -> dict[str, str]:
    ids = []
    for cid in chunk_ids:
        try:
            ids.append(uuid.UUID(cid))
        except ValueError:
            continue
    with session_scope(readonly=True) as session:
        rows = session.execute(select(Chunk.id, Chunk.text).where(Chunk.id.in_(ids))).all()
    return {str(i): t for i, t in rows}


def light_check(response: QAResponse) -> QAResponse:
    """T1: NLI only, no LLM judge (claims the NLI cannot settle are marked weak)."""
    ids = [c.chunk_id for claim in response.claims for c in claim.citations]
    verifier = Verifier(shared_nli(), None, get_settings().nli_doubt_band)
    return verify_t1(response, _chunk_texts(ids), verifier)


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
        claim_check=light_check if settings.t1_light_verification else None,
    )


@lru_cache(maxsize=1)
def get_qa_service() -> QAService:
    return build_qa_service(get_settings())
