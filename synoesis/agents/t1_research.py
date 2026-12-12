"""T1 Research agent steps. No side-effect tools: retrieval is read-only, generation only
fills a typed object, and citations are checked by code."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

from synoesis.agents.citations import VerifiedAnswer, verify_citations
from synoesis.agents.prompts import research_messages
from synoesis.agents.schemas import LLMAnswer
from synoesis.llm.budgets import Budget
from synoesis.llm.provider import LLMProvider, LLMResult
from synoesis.retrieval.hybrid_search import RetrievedChunk, Retriever, SearchFilters


class ResearchAgent:
    def __init__(self, retriever: Retriever, provider: LLMProvider) -> None:
        self.retriever = retriever
        self.provider = provider

    def retrieve(self, question: str, filters: SearchFilters) -> list[RetrievedChunk]:
        # Defense in depth: the search already filters suspected chunks.
        return [c for c in self.retriever.retrieve(question, filters) if not c.injection_suspected]

    def generate(
        self,
        question: str,
        chunks: list[RetrievedChunk],
        budget: Budget,
        notes: dict[str, dict[str, str]] | None = None,
    ) -> LLMResult[LLMAnswer]:
        system, user = research_messages(question, chunks, datetime.now(UTC), notes)
        return self.provider.generate(system, user, LLMAnswer, "light", budget)

    def stream(
        self,
        question: str,
        chunks: list[RetrievedChunk],
        budget: Budget,
        notes: dict[str, dict[str, str]] | None = None,
    ) -> Iterator[str]:
        """Raw JSON deltas of an `LLMAnswer`; the caller validates the whole at the end."""
        system, user = research_messages(question, chunks, datetime.now(UTC), notes)
        return self.provider.stream_text(system, user, "light", budget, "qa")

    @staticmethod
    def verify(answer: LLMAnswer, chunks: list[RetrievedChunk]) -> VerifiedAnswer:
        return verify_citations(answer, chunks)
