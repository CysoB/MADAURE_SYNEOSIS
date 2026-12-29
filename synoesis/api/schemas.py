"""Typed API responses (exported in OpenAPI, from which the TypeScript client is generated).
Collected text is returned as plain text: every client must render it as text, never HTML."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from synoesis.agents.schemas import ClaimRating

ConfirmationLevel = Literal["single_source", "corroborated", "widely_reported"]
Precision = Literal["point", "maritime", "city", "admin1", "country", "media"]


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class DocumentOut(BaseModel):
    id: str
    source_id: str
    channel: str
    url: str
    title: str
    summary: str
    language: str | None
    countries: list[str]
    # The four dates are always kept and displayed separately.
    event_time: datetime | None
    published_at: datetime | None
    collected_at: datetime
    updated_at: datetime | None
    injection_suspected: bool
    injection_score: float | None
    origin_cluster_id: str
    wire_agency: str | None
    epistemic_status: str


class ReliabilityOut(BaseModel):
    grade: str
    base: float
    claims: int
    corroborated: int
    score: float
    formula: str


class SourceOut(BaseModel):
    id: str
    name: str
    kind: str
    status: str
    language: str | None
    country: str | None
    categories: list[str]
    reliability: str
    reliability_score: ReliabilityOut
    fulltext: str
    schedule: str
    license: str
    commercial_use: bool
    documents: int
    consecutive_failures: int
    fallback_active: bool
    last_run_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None
    last_health: dict[str, Any] | None
    # Registry sheet (v0.4). `secret_ref` is the name of a variable, never its value.
    connector_type: str | None = None
    source_kind: str | None = None
    terms_url: str | None = None
    rights_policy: str | None = None
    auth_type: str | None = None
    secret_ref: str | None = None
    blocked_reason: str | None = None
    quota_value: int | None = None
    quota_period: str | None = None
    quota_used: int | None = None
    quota_remaining: int | None = None
    quota_resets_at: datetime | None = None
    oauth_expires_at: datetime | None = None
    reliability_grade: str = "F"
    reliability_detail: dict[str, Any] = {}


class EntityRef(BaseModel):
    id: str
    name: str
    type: str
    qid: str | None


class EventOut(BaseModel):
    id: str
    title: str
    description: str | None
    category: str
    lexical_category: str | None = None
    llm_category: str | None = None
    category_status: str | None = None  # automatic, uncertain or validated (by an analyst)
    category_confidence: float | None = None
    category_model: str | None = None
    category_version: str | None = None
    plover_type: str | None = None
    acled_type: str | None = None
    place_name: str | None
    country_code: str | None
    precision: Precision | None
    lat: float | None
    lon: float | None
    # Real-world time, distinct from the first/last publication and system dates.
    event_time: datetime | None
    event_time_to: datetime | None
    first_reported_at: datetime | None
    last_reported_at: datetime | None
    created_at: datetime
    updated_at: datetime
    epistemic_status: str
    confirmation_level: ConfirmationLevel
    independent_origins: int
    publishers_count: int
    contradiction_count: int


class DocumentRef(BaseModel):
    id: str
    title: str
    url: str
    source_id: str
    source_name: str
    reliability: str
    language: str | None
    published_at: datetime | None
    collected_at: datetime
    wire_agency: str | None


class OriginGroup(BaseModel):
    """Documents sharing one syndication origin count as a single independent source."""

    origin_cluster_id: str
    documents: list[DocumentRef]


class ClaimOut(BaseModel):
    id: str
    text: str
    quote: str | None
    subject: str | None
    predicate: str | None
    object: str | None
    epistemic_status: str
    tainted: bool
    document_id: str
    chunk_id: str | None
    source_id: str
    url: str
    published_at: datetime | None
    language: str | None
    rating: ClaimRating | None = None


class ContradictionOut(BaseModel):
    claim_a_id: str
    claim_b_id: str
    text_a: str
    text_b: str
    score: float
    # What they disagree on, with the two versions as written in the sources.
    kind: str | None = None
    reason: str | None = None
    version_a: str | None = None
    version_b: str | None = None


class EventUpdateOut(BaseModel):
    at: datetime
    kind: str
    detail: dict[str, Any]


class EventDetail(EventOut):
    sources: list[OriginGroup]
    claims: list[ClaimOut]
    contradictions: list[ContradictionOut]
    entities: list[EntityRef]
    history: list[EventUpdateOut]


class EntityOut(BaseModel):
    id: str
    name: str
    type: str
    qid: str | None
    description: str | None
    aliases: list[str]
    country_code: str | None
    lat: float | None
    lon: float | None
    mention_count: int
    first_seen: datetime | None
    last_seen: datetime | None


class EntityDetail(EntityOut):
    link_confidence: float | None
    geonames_id: int | None
    events: int


class GraphNode(BaseModel):
    id: str
    kind: Literal["entity", "event"]
    label: str
    type: str
    attributes: dict[str, Any]


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    type: str
    label: str | None
    weight: float
    epistemic_status: str
    valid_from: datetime | None
    recorded_from: datetime
    recorded_to: datetime | None
    claim_ids: list[str]


class GraphOut(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    truncated: bool
    as_of: datetime | None


class TimelineItem(BaseModel):
    event_id: str
    title: str
    category: str
    time_from: datetime | None
    confirmation_level: str | None
    recorded_from: datetime
    weight: float


class Geometry(BaseModel):
    type: Literal["Point"] = "Point"
    coordinates: tuple[float, float]


class MapFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: Geometry
    properties: dict[str, Any]


class MapEvents(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[MapFeature]
    aggregated: bool = Field(description="True when points are aggregated in H3 cells")
    h3_resolution: int | None = None
    total: int


class HeatPoint(BaseModel):
    lat: float
    lon: float
    weight: float


class HistogramBin(BaseModel):
    start: datetime
    count: int
    # Widely reported, or confirmed by at least three independent origins.
    major: int = 0
    # Mean and spread of the previous 8 weeks; null when the history is too short.
    mean: float | None = None
    low: float | None = None
    high: float | None = None


class Histogram(BaseModel):
    interval: Literal["hour", "day", "week"]
    date_field: Literal["event", "published"]
    bins: list[HistogramBin]


class SeriesPoint(BaseModel):
    day: str
    value: float | None


class KPI(BaseModel):
    key: str
    label: str
    value: float | None
    unit: str
    definition: str
    breakdown: dict[str, float] = Field(default_factory=dict)
    previous: float | None = None  # same measure over the period just before
    series: list[SeriesPoint] = Field(default_factory=list)  # last 7 days


class KPIResponse(BaseModel):
    period_days: int
    computed_at: datetime
    kpis: list[KPI]


class UnusualZone(BaseModel):
    """Poisson surprise of the event count in the window, against the base rate before it."""

    country_code: str
    count: int
    expected: float
    p_value: float
    surprise: float
    history_days: float
    status: Literal["unusual", "normal", "insufficient_history"]
    lat: float | None
    lon: float | None


class TopEntity(BaseModel):
    id: str
    name: str
    type: str
    mentions: int


class LLMUsageDay(BaseModel):
    day: str
    model: str
    purpose: str
    calls: int
    input_tokens: int
    output_tokens: int
    rate_limited: int
    errors: int
    latency_p50_ms: float | None
    latency_p95_ms: float | None
    ttft_p50_ms: float | None


class LLMUsageAgent(BaseModel):
    purpose: str
    calls: int
    input_tokens: int
    output_tokens: int


class LLMUsageOut(BaseModel):
    daily_budget: int
    used_today: int
    rate_limited_7d: int
    client_ttft_p50_ms: float | None
    days: list[LLMUsageDay]
    by_agent: list[LLMUsageAgent] = []


class TraceSpan(BaseModel):
    trace_id: str | None
    span_id: str | None
    parent_id: str | None
    name: str
    service: str | None
    start: str
    duration_ms: float
    status: str
    attributes: dict[str, Any]
