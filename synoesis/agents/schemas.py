"""Typed objects exchanged by the QA chain. The LLM only ever fills `LLMAnswer`;
everything the user sees is rebuilt and checked by code."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Epistemic = Literal["verified_fact", "reported_claim", "inference", "hypothesis", "prediction"]


class Tier(StrEnum):
    T0 = "T0"
    T1 = "T1"
    T2 = "T2"
    UNAVAILABLE = "unavailable"
    REJECTED = "rejected"


class Intent(StrEnum):
    COUNT = "count"
    LIST = "list"
    SUMMARY = "summary"
    FACTUAL = "factual"
    CORRELATION = "correlation"
    FORECAST = "forecast"


class LLMClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    chunk_ids: list[str]
    epistemic_status: Epistemic


class LLMAnswer(BaseModel):
    """Structured output required from the model (unexpected fields invalidate it)."""

    model_config = ConfigDict(extra="forbid")
    answer: str
    claims: list[LLMClaim]
    missing_information: str | None
    sources: list[str]


class ClaimRating(BaseModel):
    """Computed by code, never by a model. The two Admiralty grades stay separate."""

    source_reliability: str = Field(description="A-F, most reliable of the cited sources")
    credibility: int = Field(ge=1, le=6, description="1 confirmed ... 6 cannot be judged")
    credibility_reason: str
    confidence: Literal["faible", "moyenne", "élevée"]
    confidence_reason: str


class Citation(BaseModel):
    chunk_id: str
    document_id: str
    title: str
    url: str
    source_id: str
    reliability: str
    published_at: datetime | None = None
    event_time: datetime | None = None
    origin_cluster_id: str | None = None
    excerpt: str = ""  # start of the cited chunk, plain text (shown on hover)


class AnswerClaim(BaseModel):
    text: str
    epistemic_status: Epistemic
    citations: list[Citation]
    note: str | None = None
    verdict: Literal["supported", "weak", "contradicted", "unsupported"] | None = None
    rating: ClaimRating | None = None


class RemovedClaim(BaseModel):
    text: str
    invalid_chunk_ids: list[str]
    reason: str


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    model: str | None = None


ConfirmationLevel = Literal["single_source", "corroborated", "widely_reported"]


class EventEvidence(BaseModel):
    """Cited chunks grouped by the event their claims were attached to."""

    event_id: str
    title: str
    category: str
    confirmation_level: ConfirmationLevel
    independent_origins: int
    contradiction_count: int
    chunk_ids: list[str]


class AskContext(BaseModel):
    """Context inherited from the UI (current zone, period, selected entity)."""

    model_config = ConfigDict(extra="forbid")
    countries: list[str] = Field(default_factory=list, max_length=20)
    date_from: datetime | None = None
    date_to: datetime | None = None
    entity_name: str | None = Field(default=None, max_length=200)
    focus: str | None = Field(default=None, max_length=240)


class QAResponse(BaseModel):
    question: str
    tier: Tier
    intent: Intent | None = None
    answer: str
    claims: list[AnswerClaim] = Field(default_factory=list)
    missing_information: str | None = None
    sources: list[Citation] = Field(default_factory=list)
    events: list[EventEvidence] = Field(default_factory=list)
    abstained: bool = False
    abstention_reason: str | None = None
    removed_claims: list[RemovedClaim] = Field(default_factory=list)
    # Confidence of the whole answer: the one of its weakest claim.
    confidence: Literal["faible", "moyenne", "élevée"] | None = None
    confidence_reason: str | None = None
    faithfulness: float | None = None  # share of supported claims (light NLI verification)
    data: list[dict[str, Any]] = Field(default_factory=list)  # T0 rows
    filters: dict[str, Any] = Field(default_factory=dict)
    usage: Usage = Field(default_factory=Usage)
    trace_id: str | None = None
    flow: str | None = Field(default=None, description="Way the question was answered")
    degraded: str | None = Field(default=None, description="Why the answer is not written")
    data_as_of: datetime | None = Field(default=None, description="Latest date of its evidence")
    computed_at: datetime | None = None
    latency_ms: int | None = None
    prompt_version: str | None = Field(default=None, description="File and fingerprint")
    # Set when the answer was read from the cache: it was computed at `computed_at`.
    cache: Literal["exact", "semantic"] | None = None
