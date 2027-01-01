"""SQLAlchemy ORM models. PostgreSQL is the single source of truth.

v0.1: sources, documents, chunks, outbox, runs, audit. v0.2 (R4/R5): mentions, entities,
claims, events (+ updates, contradictions), bi-temporal relations, GeoNames gazetteer,
processing fingerprints, LLM cache and usage.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from typing import Any

from geoalchemy2 import Geometry
from sqlalchemy import (
    REAL,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class EpistemicStatus(enum.StrEnum):
    verified_fact = "verified_fact"
    reported_claim = "reported_claim"
    inference = "inference"
    hypothesis = "hypothesis"
    prediction = "prediction"


epistemic_enum = Enum(EpistemicStatus, name="epistemic_status", native_enum=True)


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    kind: Mapped[str] = mapped_column(String(64))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    language: Mapped[str | None] = mapped_column(String(8))
    country: Mapped[str | None] = mapped_column(String(2))
    categories: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    reliability: Mapped[str] = mapped_column(String(1), default="F")
    fulltext: Mapped[str] = mapped_column(String(16), default="metadata_only")
    schedule: Mapped[str] = mapped_column(String(64))
    license: Mapped[str] = mapped_column(String(256), default="unknown")
    commercial_use: Mapped[bool] = mapped_column(Boolean, default=False)
    # Registry sheet (chantier 7): a connector never runs while one of these is missing.
    connector_type: Mapped[str | None] = mapped_column(String(16))
    endpoint: Mapped[str | None] = mapped_column(Text)
    terms_url: Mapped[str | None] = mapped_column(Text)
    quota_value: Mapped[int | None] = mapped_column(Integer)
    quota_period: Mapped[str | None] = mapped_column(String(16))
    auth_type: Mapped[str | None] = mapped_column(String(32))
    secret_ref: Mapped[str | None] = mapped_column(String(64))  # variable name, never the value
    rights_policy: Mapped[str | None] = mapped_column(String(16))
    source_kind: Mapped[str | None] = mapped_column(String(16))
    # Admiralty reliability computed from the source's own history (F = cannot be judged).
    # `reliability` above stays the editorial prior written in the registry.
    reliability_grade: Mapped[str] = mapped_column(String(1), default="F", server_default="F")
    reliability_detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    reliability_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who controls the outlet (see `ingest/core/ownership.py`), then the sourced facts of its
    # sheet: {field: {value, evidence}}. Written from documents, never by a model.
    ownership: Mapped[str | None] = mapped_column(String(24))
    profile: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    status: Mapped[str] = mapped_column(String(16), default="probation", index=True)
    # What the user asked for this source (see `flow.sources.Control`); outlives the registry.
    control: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    fetch_state: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_health: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), index=True)
    channel: Mapped[str] = mapped_column(String(32))
    url: Mapped[str] = mapped_column(Text)
    canonical_url: Mapped[str] = mapped_column(Text, index=True)
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(8), index=True)
    countries: Mapped[list[str]] = mapped_column(ARRAY(String(2)), default=list)
    raw_ref: Mapped[str] = mapped_column(Text)
    raw_sha256: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    content_policy: Mapped[str] = mapped_column(String(16))
    robots_allowed: Mapped[bool | None] = mapped_column(Boolean)
    # Four distinct dates (architecture, "Temporalité").
    event_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    injection_suspected: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    injection_score: Mapped[float] = mapped_column(Float, default=0.0)
    injection_detector: Mapped[str | None] = mapped_column(String(64))
    sanitize_report: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    origin_cluster_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    wire_agency: Mapped[str | None] = mapped_column(String(16))
    duplicate_of: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    minhash: Mapped[bytes | None] = mapped_column(LargeBinary)
    epistemic_status: Mapped[EpistemicStatus] = mapped_column(
        epistemic_enum, default=EpistemicStatus.reported_claim
    )
    tainted: Mapped[bool] = mapped_column(Boolean, default=True)
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, default=dict)
    # Provenance: with url, collected_at (= fetched_at), published_at and raw_sha256.
    connector_version: Mapped[str | None] = mapped_column(String(64))
    # The page no longer exists at its source: kept for provenance, never cited again.
    retracted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recheck_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 2: followed subject or priority source, 1: ordinary, 0: low. Decides the order of work.
    priority: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    # Why the analysis is put off (« métadonnées seulement »); null: it follows its course.
    hold: Mapped[str | None] = mapped_column(String(24))

    chunks: Mapped[list[Chunk]] = relationship(back_populates="document", order_by="Chunk.ordinal")

    __table_args__ = (Index("ix_documents_countries", "countries", postgresql_using="gin"),)


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    char_count: Mapped[int] = mapped_column(Integer)
    # Stored so projections can be rebuilt without recomputing embeddings.
    embedding: Mapped[list[float] | None] = mapped_column(ARRAY(REAL))
    embedding_model: Mapped[str | None] = mapped_column(String(128))
    # Marked once at ingestion, never deleted; retrieval excludes marked passages.
    injection_suspected: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    injection_score: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    injection_detector: Mapped[str | None] = mapped_column(String(64))
    chunker_version: Mapped[str | None] = mapped_column(String(16))

    document: Mapped[Document] = relationship(back_populates="chunks")


class DocumentVersion(Base):
    """What a document said before its source changed it, with the difference."""

    __tablename__ = "document_versions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    replaced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    content_hash: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    diff: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Outbox(Base):
    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    aggregate_type: Mapped[str] = mapped_column(String(32))
    aggregate_id: Mapped[str] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)


class IngestRun(Base):
    __tablename__ = "ingest_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    items_fetched: Mapped[int] = mapped_column(Integer, default=0)
    items_new: Mapped[int] = mapped_column(Integer, default=0)
    items_duplicate: Mapped[int] = mapped_column(Integer, default=0)
    items_updated: Mapped[int] = mapped_column(Integer, default=0)
    items_quarantined: Mapped[int] = mapped_column(Integer, default=0)
    items_suspected: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(String(32))


class Quarantine(Base):
    """Items that must never reach the index: unknown senders, subscription confirmations."""

    __tablename__ = "quarantine"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), index=True)
    reason: Mapped[str] = mapped_column(String(64))
    raw_ref: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    trace_id: Mapped[str | None] = mapped_column(String(32))


class QATrace(Base):
    __tablename__ = "qa_traces"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    question: Mapped[str] = mapped_column(Text)
    tier: Mapped[str] = mapped_column(String(16))
    intent: Mapped[str] = mapped_column(String(32))
    response: Mapped[dict[str, Any]] = mapped_column(JSONB)
    chunk_ids: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    abstained: Mapped[bool] = mapped_column(Boolean, default=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    trace_id: Mapped[str | None] = mapped_column(String(32), index=True)


# --- R4/R5 placeholders (created, unused in v0.1) -----------------------------------


class Entity(Base):
    """Canonical entity. `norm_key` is `wd:<QID>` when linked to Wikidata, otherwise
    `<type>:<normalized name>` (local entity, no QID)."""

    __tablename__ = "entities"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    norm_key: Mapped[str] = mapped_column(String(300), unique=True)
    wikidata_qid: Mapped[str | None] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    description: Mapped[str | None] = mapped_column(Text)
    aliases: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    link_confidence: Mapped[float | None] = mapped_column(Float)
    country_code: Mapped[str | None] = mapped_column(String(2))
    geonames_id: Mapped[int | None] = mapped_column(Integer)
    geom: Mapped[Any] = mapped_column(Geometry("POINT", srid=4326), nullable=True)
    mention_count: Mapped[int] = mapped_column(Integer, default=0)
    first_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, default=dict)


class Mention(Base):
    __tablename__ = "mentions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("chunks.id", ondelete="CASCADE"))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("entities.id", ondelete="SET NULL"), index=True
    )
    text: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(String(32))
    start: Mapped[int] = mapped_column(Integer)
    end: Mapped[int] = mapped_column(Integer)
    score: Mapped[float] = mapped_column(Float)


class Event(Base):
    __tablename__ = "events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    category: Mapped[str] = mapped_column(String(64), index=True)
    prior_category: Mapped[str | None] = mapped_column(String(64))
    categories: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    tone: Mapped[str | None] = mapped_column(String(16))
    tone_score: Mapped[float | None] = mapped_column(Float)
    # Language-model category, kept beside `category` so the lexical label stays comparable.
    llm_category: Mapped[str | None] = mapped_column(String(64))
    # Original lexical label, kept even if `category` is later revised.
    lexical_category: Mapped[str | None] = mapped_column(String(64))
    # automatic | validated | uncertain
    category_status: Mapped[str] = mapped_column(String(16), default="automatic")
    # Who chose `category`: "local-classifier", "lexical", an LLM name or "analyst".
    category_model: Mapped[str | None] = mapped_column(String(128))
    category_version: Mapped[str | None] = mapped_column(String(64))
    category_confidence: Mapped[float | None] = mapped_column(Float)
    # Correspondence with the PLOVER and ACLED ontologies (None: no equivalent type).
    plover_type: Mapped[str | None] = mapped_column(String(16))
    acled_type: Mapped[str | None] = mapped_column(String(48))
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    geom: Mapped[Any] = mapped_column(Geometry("GEOMETRY", srid=4326), nullable=True)
    place_name: Mapped[str | None] = mapped_column(Text)
    country_code: Mapped[str | None] = mapped_column(String(2), index=True)
    precision: Mapped[str | None] = mapped_column(String(16))
    # Real-world time of the event, distinct from publication and collection dates.
    time_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    time_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    epistemic_status: Mapped[EpistemicStatus] = mapped_column(epistemic_enum)
    confidence: Mapped[float | None] = mapped_column(Float)
    independent_origins: Mapped[int] = mapped_column(Integer, default=0)
    publishers_count: Mapped[int] = mapped_column(Integer, default=0)
    confirmation_level: Mapped[str] = mapped_column(String(20), default="single_source")
    contradiction_count: Mapped[int] = mapped_column(Integer, default=0)
    first_reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    entity_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    embedding: Mapped[list[float] | None] = mapped_column(ARRAY(REAL))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Kind of an `EventUpdate`, written by the enrichment and read by the alerts.
CONFIRMATION_CHANGED = "confirmation_changed"


class EventUpdate(Base):
    """History of an event: creation, attached claims, confirmation changes, contradictions."""

    __tablename__ = "event_updates"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), index=True
    )
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kind: Mapped[str] = mapped_column(String(32))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Claim(Base):
    __tablename__ = "claims"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("chunks.id", ondelete="CASCADE"))
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("events.id", ondelete="SET NULL"), index=True
    )
    subject: Mapped[str | None] = mapped_column(Text)
    predicate: Mapped[str | None] = mapped_column(Text)
    object: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    quote: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(32))
    language: Mapped[str | None] = mapped_column(String(8))
    place: Mapped[str | None] = mapped_column(Text)
    geom: Mapped[Any] = mapped_column(Geometry("POINT", srid=4326), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(2))
    precision: Mapped[str | None] = mapped_column(String(16))
    time_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    time_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    epistemic_status: Mapped[EpistemicStatus] = mapped_column(epistemic_enum)
    confidence: Mapped[float | None] = mapped_column(Float)
    tainted: Mapped[bool] = mapped_column(Boolean, default=True)
    entity_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    embedding: Mapped[list[float] | None] = mapped_column(ARRAY(REAL))
    model: Mapped[str | None] = mapped_column(String(128))
    # Provenance: llm | structured | fake (the fake provider only ever writes test databases).
    extractor: Mapped[str] = mapped_column(String(32), default="llm", index=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    # Admiralty credibility 1 (confirmed) to 6 (cannot be judged), computed by code.
    credibility: Mapped[int | None] = mapped_column(SmallInteger)
    credibility_reason: Mapped[str | None] = mapped_column(Text)
    # « Retirée par la source »: its sentence left the article, or the article itself is gone.
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    extracted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Contradiction(Base):
    __tablename__ = "contradictions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), index=True
    )
    claim_a_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"))
    claim_b_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"))
    score: Mapped[float] = mapped_column(Float)
    # number | date | place | role | negation | statement (sentence level, NLI)
    kind: Mapped[str] = mapped_column(String(16), default="statement")
    detector: Mapped[str] = mapped_column(String(32), default="nli")
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # both versions
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (Index("uq_contradiction_pair", "claim_a_id", "claim_b_id", unique=True),)


class Relation(Base):
    """Bi-temporal edge: valid time (world) and recorded time (system knowledge).
    `edge_key` identifies the logical edge; at most one open version (recorded_to NULL)."""

    __tablename__ = "relations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    edge_key: Mapped[str] = mapped_column(String(200))
    src_entity_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("entities.id"), index=True)
    dst_entity_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("entities.id"), index=True)
    src_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("events.id"), index=True)
    dst_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("events.id"), index=True)
    relation_type: Mapped[str] = mapped_column(String(64), index=True)
    label: Mapped[str | None] = mapped_column(Text)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recorded_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    recorded_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    epistemic_status: Mapped[EpistemicStatus] = mapped_column(epistemic_enum)
    claim_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    confidence: Mapped[float | None] = mapped_column(Float)
    # Provenance of the claim (or rule) that created the edge.
    extractor: Mapped[str | None] = mapped_column(String(32), index=True)
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(32))

    __table_args__ = (
        Index(
            "uq_relations_open_edge",
            "edge_key",
            unique=True,
            postgresql_where="recorded_to IS NULL",
        ),
    )


class FactionHypothesis(Base):
    """Analytical grouping. Always a hypothesis until an analyst corroborates it.
    `signature` is the stable identity of the member set; closing `recorded_to` keeps history."""

    __tablename__ = "faction_hypotheses"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    signature: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(32))
    member_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    central_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    claim_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    event_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    cohesion: Mapped[float] = mapped_column(Float, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    recorded_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    method: Mapped[str] = mapped_column(String(64), default="recurrent-stance")
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    epistemic_status: Mapped[EpistemicStatus] = mapped_column(
        epistemic_enum, default=EpistemicStatus.hypothesis
    )

    __table_args__ = (
        Index(
            "uq_faction_open_signature",
            "signature",
            unique=True,
            postgresql_where="recorded_to IS NULL",
        ),
    )


class Hyperedge(Base):
    """Collective interaction: one event whose claims cite three or more entities together.

    Binary graph edges are not copied here. A closed `recorded_to` keeps the previous version.
    """

    __tablename__ = "hyperedges"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    signature: Mapped[str] = mapped_column(String(200))
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id"), index=True)
    interaction_type: Mapped[str] = mapped_column(String(32), index=True)
    category: Mapped[str | None] = mapped_column(String(64))
    country_code: Mapped[str | None] = mapped_column(String(2))
    title: Mapped[str] = mapped_column(Text)
    member_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    roles: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    claim_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    document_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recorded_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    recorded_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    epistemic_status: Mapped[EpistemicStatus] = mapped_column(
        epistemic_enum, default=EpistemicStatus.reported_claim
    )
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)

    __table_args__ = (
        Index(
            "uq_hyperedges_open_signature",
            "signature",
            unique=True,
            postgresql_where="recorded_to IS NULL",
        ),
    )


# --- Gazetteer (GeoNames offline dump) -----------------------------------------------------


class GeoPlace(Base):
    __tablename__ = "geonames_places"

    geonameid: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(Text)
    country_code: Mapped[str] = mapped_column(String(2), index=True)
    admin1_code: Mapped[str | None] = mapped_column(String(20))
    feature_code: Mapped[str | None] = mapped_column(String(10))
    population: Mapped[int] = mapped_column(BigInteger, default=0)
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)


class GeoName(Base):
    """Normalized name or alternate name -> place (cities, admin1 areas)."""

    __tablename__ = "geonames_names"

    name_norm: Mapped[str] = mapped_column(String(200), primary_key=True)
    geonameid: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    kind: Mapped[str] = mapped_column(String(10), default="city")


class GeoAdmin1(Base):
    __tablename__ = "geonames_admin1"

    code: Mapped[str] = mapped_column(String(30), primary_key=True)  # e.g. "DZ.04"
    name: Mapped[str] = mapped_column(Text)
    geonameid: Mapped[int | None] = mapped_column(Integer)


class GeoCountry(Base):
    __tablename__ = "geonames_countries"

    iso2: Mapped[str] = mapped_column(String(2), primary_key=True)
    iso3: Mapped[str] = mapped_column(String(3))
    name: Mapped[str] = mapped_column(Text)
    capital: Mapped[str | None] = mapped_column(Text)
    population: Mapped[int] = mapped_column(BigInteger, default=0)
    geonameid: Mapped[int | None] = mapped_column(Integer)


# --- Processing bookkeeping ------------------------------------------------------------------


class ProcessingStep(Base):
    """One row per (document, step): the fingerprint prevents any reprocessing."""

    __tablename__ = "processing_steps"

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    step: Mapped[str] = mapped_column(String(32), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    done_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class WikidataCache(Base):
    __tablename__ = "wikidata_cache"

    key: Mapped[str] = mapped_column(String(300), primary_key=True)
    payload: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LLMCache(Base):
    """Structured LLM outputs keyed by SHA-256 of (purpose, prompt version, model, input)."""

    __tablename__ = "llm_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LLMUsage(Base):
    __tablename__ = "llm_usage"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(128))
    purpose: Mapped[str] = mapped_column(String(32))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[float | None] = mapped_column(Float)
    ttft_ms: Mapped[float | None] = mapped_column(Float)
    # Part of the input read from the prompt cache of the provider, when it says so.
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(16))  # ok | rate_limited | error
    error: Mapped[str | None] = mapped_column(Text)


# --- Session 3: investigations, forecasting, watchlists, alerts, physical signals --------


class Investigation(Base):
    """A T2 investigation, persisted with every emitted step so it can be replayed."""

    __tablename__ = "investigations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    question: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    route: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    plan_sha256: Mapped[str | None] = mapped_column(String(64))
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    faithfulness: Mapped[float | None] = mapped_column(Float)
    partial: Mapped[bool] = mapped_column(Boolean, default=False)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    # Key judgements, probabilities, confidence, indicators and gaps.
    assessment: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Evidence x hypotheses matrix; the analyst may edit its cells.
    ach: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # status "queued": waits for the model quota, with the reason shown to the analyst.
    not_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    queue_reason: Mapped[str | None] = mapped_column(Text)
    checkpoint: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # finished steps
    confidence_version: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ForecastQuestion(Base):
    __tablename__ = "forecast_questions"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(32))  # count_at_least | above_p90
    category: Mapped[str] = mapped_column(String(32))
    country_code: Mapped[str] = mapped_column(String(2))
    horizon_days: Mapped[int] = mapped_column(Integer)
    threshold: Mapped[int | None] = mapped_column(Integer)
    base_source: Mapped[str] = mapped_column(String(32))  # ucdp | events
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Forecast(Base):
    """Immutable once issued (a trigger refuses any change to the issued fields)."""

    __tablename__ = "forecasts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    question_id: Mapped[str] = mapped_column(ForeignKey("forecast_questions.id"), index=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolves_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    model: Mapped[str] = mapped_column(String(32))
    data_version: Mapped[str] = mapped_column(String(64))
    forecastable: Mapped[bool] = mapped_column(Boolean, default=True)
    probability: Mapped[float | None] = mapped_column(Float)
    expected: Mapped[float | None] = mapped_column(Float)
    interval_low: Mapped[float | None] = mapped_column(Float)
    interval_high: Mapped[float | None] = mapped_column(Float)
    distribution: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Filled by the resolution task only.
    outcome_count: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[float | None] = mapped_column(Float)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scores: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class Scenario(Base):
    __tablename__ = "scenarios"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    investigation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("investigations.id", ondelete="SET NULL"), index=True
    )
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    kind: Mapped[str] = mapped_column(String(16))  # trend | escalation | deescalation
    title: Mapped[str] = mapped_column(Text)
    narrative: Mapped[str] = mapped_column(Text)
    assumptions: Mapped[list[str]] = mapped_column(JSONB, default=list)
    indicators: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    probability_low: Mapped[float | None] = mapped_column(Float)
    probability_high: Mapped[float | None] = mapped_column(Float)
    forecast_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    evidence_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    epistemic_status: Mapped[EpistemicStatus] = mapped_column(epistemic_enum)
    verdict: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Watchlist(Base):
    __tablename__ = "watchlists"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    entity_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    countries: Mapped[list[str]] = mapped_column(JSONB, default=list)
    bbox: Mapped[list[float] | None] = mapped_column(JSONB)  # [west, south, east, north]
    polygon: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # GeoJSON Polygon
    zones: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)  # named bboxes
    categories: Mapped[list[str]] = mapped_column(JSONB, default=list)
    keywords: Mapped[list[str]] = mapped_column(JSONB, default=list)
    signal_types: Mapped[list[str]] = mapped_column(JSONB, default=list)
    thresholds: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    rules: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)  # indicator rules
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    watchlist_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("watchlists.id", ondelete="CASCADE"), index=True
    )
    rule: Mapped[str] = mapped_column(String(48))
    severity: Mapped[str] = mapped_column(String(16))  # info | warning | critical
    dedup_key: Mapped[str] = mapped_column(String(300), index=True)
    group_key: Mapped[str] = mapped_column(String(300), index=True)
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Signal(Base):
    """Physical-signal time series (raw positions kept 48 hours, aggregates kept)."""

    __tablename__ = "signals"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32))  # opensky | aisstream | ioda | portwatch
    signal_type: Mapped[str] = mapped_column(String(48))
    zone: Mapped[str] = mapped_column(String(128))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    value: Mapped[float] = mapped_column(Float)
    raw: Mapped[bool] = mapped_column(Boolean, default=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    geom: Mapped[Any] = mapped_column(Geometry("POINT", srid=4326), nullable=True)

    __table_args__ = (
        Index("ix_signals_series", "source", "signal_type", "zone", "ts"),
        Index("ix_signals_raw_ts", "raw", "ts"),
    )


class SignalAnomaly(Base):
    """An anomaly is an inference: it may be linked to an event, never confirm one alone."""

    __tablename__ = "signal_anomalies"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    source: Mapped[str] = mapped_column(String(32))
    signal_type: Mapped[str] = mapped_column(String(48))
    zone: Mapped[str] = mapped_column(String(128), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    value: Mapped[float] = mapped_column(Float)
    baseline: Mapped[float | None] = mapped_column(Float)
    score: Mapped[float] = mapped_column(Float)
    description: Mapped[str] = mapped_column(Text)
    epistemic_status: Mapped[EpistemicStatus] = mapped_column(
        epistemic_enum, default=EpistemicStatus.inference
    )
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("events.id", ondelete="SET NULL"), index=True
    )
    geom: Mapped[Any] = mapped_column(Geometry("POINT", srid=4326), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("source", "signal_type", "zone", "ts", name="uq_signal_anomaly"),
    )


class EventCorrelation(Base):
    """A sourced link between two events. Similarity is never stored as causality."""

    __tablename__ = "event_correlations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    signature: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32), index=True)
    left_event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), index=True
    )
    right_event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), index=True
    )
    confidence: Mapped[float] = mapped_column(Float)
    explanation: Mapped[str] = mapped_column(Text)
    shared_entity_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), default=list
    )
    source_ids: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    claim_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    epistemic_status: Mapped[EpistemicStatus] = mapped_column(
        epistemic_enum, default=EpistemicStatus.inference
    )
    method: Mapped[str] = mapped_column(String(64), default="correlate-v1")
    recorded_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    recorded_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index(
            "uq_correlation_open_signature",
            "signature",
            unique=True,
            postgresql_where="recorded_to IS NULL",
        ),
    )


class AnalysisJob(Base):
    """Resumable batch. Progress is the number of items already written, not a guess."""

    __tablename__ = "analysis_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16), default="running")
    processed: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class QualityRun(Base):
    """One evaluation pass. Scores come from stored annotations and corpus checks."""

    __tablename__ = "quality_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    notes: Mapped[str] = mapped_column(Text, default="")


# --- v0.4: evaluation, audit, quotas, briefs, reference forecasts ------------------------


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tag: Mapped[str] = mapped_column(String(64))
    suite: Mapped[str] = mapped_column(String(32))
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    items: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str | None] = mapped_column(String(200))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_eval_runs_tag_suite", "tag", "suite", "at"),)


class SourceQuotaUsage(Base):
    __tablename__ = "source_quota_usage"

    source_id: Mapped[str] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
    )
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    used: Mapped[int] = mapped_column(Integer, default=0)


class AnswerAudit(Base):
    """Append-only journal (database triggers refuse UPDATE, DELETE and TRUNCATE). The API
    only inserts: no route reads it, and the agents' read-only role has no access."""

    __tablename__ = "answer_audit"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    question: Mapped[str] = mapped_column(Text)
    route: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    plan_sha256: Mapped[str | None] = mapped_column(String(64))
    chunk_ids: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    output: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    verdicts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    trace_id: Mapped[str | None] = mapped_column(String(32))


class DailyBrief(Base):
    __tablename__ = "daily_briefs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    window_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_to: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    model: Mapped[str | None] = mapped_column(String(128))


class ExternalForecast(Base):
    """Monthly forecasts of the same event by VIEWS and by SYNOESIS (`provider`). Shown side by
    side, never merged."""

    __tablename__ = "external_forecasts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    provider: Mapped[str] = mapped_column(String(32))
    run_id: Mapped[str] = mapped_column(String(128))
    country_code: Mapped[str] = mapped_column(String(2))
    target_month: Mapped[date] = mapped_column(Date)
    expected_fatalities: Mapped[float | None] = mapped_column(Float)
    probability: Mapped[float | None] = mapped_column(Float)
    definition: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint(
            "provider", "run_id", "country_code", "target_month", name="uq_external_forecast"
        ),
    )


# --- v0.5: LLM capacity, local classifier, source profiles, living documents --------------


class LLMModelState(Base):
    """Quota of one model as its own response headers give it, kept across restarts."""

    __tablename__ = "llm_model_state"

    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    model: Mapped[str] = mapped_column(String(128), primary_key=True)
    available: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    limit_requests: Mapped[int | None] = mapped_column(Integer)
    remaining_requests: Mapped[int | None] = mapped_column(Integer)
    reset_requests_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    limit_tokens: Mapped[int | None] = mapped_column(Integer)
    remaining_tokens: Mapped[int | None] = mapped_column(Integer)
    reset_tokens_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LLMTask(Base):
    """Background work that needs a model. A refusal puts the task back, never closes it."""

    __tablename__ = "llm_tasks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32))
    ref: Mapped[str] = mapped_column(String(128))
    priority: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    last_error: Mapped[str | None] = mapped_column(Text)
    not_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_llm_tasks_next", "status", "priority", "id"),
        Index(
            "uq_llm_tasks_open",
            "kind",
            "ref",
            unique=True,
            postgresql_where="status IN ('pending', 'running')",
        ),
    )


class EventLabel(Base):
    """Training label of the local classifier: an analyst's decision or a distilled LLM one."""

    __tablename__ = "event_labels"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("events.id", ondelete="SET NULL"), index=True
    )
    text: Mapped[str] = mapped_column(Text)
    text_sha256: Mapped[str] = mapped_column(String(64))
    language: Mapped[str | None] = mapped_column(String(8))
    category: Mapped[str] = mapped_column(String(64))
    previous_category: Mapped[str | None] = mapped_column(String(64))
    label_source: Mapped[str] = mapped_column(String(16))  # analyst | llm
    model: Mapped[str | None] = mapped_column(String(128))
    model_version: Mapped[str | None] = mapped_column(String(64))
    actor: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("text_sha256", "label_source", name="uq_event_label_text"),)


class ClassifierVersion(Base):
    __tablename__ = "classifier_versions"

    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    embedding_model: Mapped[str] = mapped_column(String(128))
    weights: Mapped[bytes] = mapped_column(LargeBinary)  # numpy .npz, no pickled object
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    active: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EntityAlias(Base):
    """Name of an entity in another language or script, matched after normalization."""

    __tablename__ = "entity_aliases"

    entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("entities.id", ondelete="CASCADE"), primary_key=True
    )
    alias_norm: Mapped[str] = mapped_column(String(200), primary_key=True, index=True)
    alias: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(8))
    origin: Mapped[str] = mapped_column(String(16))  # wikidata | translit
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SourceProfileChange(Base):
    __tablename__ = "source_profile_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    field: Mapped[str] = mapped_column(String(32))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(128))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WatchlistBrief(Base):
    """Living brief of a watchlist: one row per version, never overwritten."""

    __tablename__ = "watchlist_briefs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    watchlist_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("watchlists.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    signature: Mapped[str] = mapped_column(String(64))  # events and claims it was built from
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    model: Mapped[str | None] = mapped_column(String(128))
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("watchlist_id", "version", name="uq_watchlist_brief_version"),
    )


class EventCoverage(Base):
    """Cached coverage comparison, recomputed when the claims of the event change."""

    __tablename__ = "event_coverage"

    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), primary_key=True
    )
    signature: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


# --- v0.6: local translation, entity merges, weak signals, narratives, annotation ----------


class Translation(Base):
    """Cache of the local translation, one row per text and target language. The original
    stays the reference; `to_check` means a fact of the original is missing here."""

    __tablename__ = "translations"

    text_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    target: Mapped[str] = mapped_column(String(8), primary_key=True)
    source_language: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(String(128))
    version: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))  # ok | to_check
    missing: Mapped[list[str]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EntityMerge(Base):
    """One merge and what it moved, so that it can be undone."""

    __tablename__ = "entity_merges"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    kept_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    merged_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    actor: Mapped[str] = mapped_column(String(128))
    reason: Mapped[str] = mapped_column(Text)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WeakSignal(Base):
    """Something new, sorted by the analyst. Never a fact nor an attribution."""

    __tablename__ = "weak_signals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(24), index=True)
    key: Mapped[str] = mapped_column(String(300), unique=True)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    country_code: Mapped[str | None] = mapped_column(String(2))
    score: Mapped[float] = mapped_column(Float, default=0.0)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    document_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    event_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)
    note: Mapped[str | None] = mapped_column(Text)
    watchlist_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("watchlists.id", ondelete="SET NULL")
    )
    scenario_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scenarios.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Narrative(Base):
    """Close statements repeated by several sources over a few days."""

    __tablename__ = "narratives"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(Text)
    title_model: Mapped[str | None] = mapped_column(String(128))  # None: words of a source
    claim_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    document_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    event_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    sources: Mapped[list[str]] = mapped_column(JSONB, default=list)
    coordination: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    first_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Annotation(Base):
    """History of the answers written in the bench datasets by a person."""

    __tablename__ = "annotations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    queue: Mapped[str] = mapped_column(String(24), index=True)
    item_id: Mapped[str] = mapped_column(String(128))
    answer: Mapped[dict[str, Any]] = mapped_column(JSONB)
    previous: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    annotator: Mapped[str] = mapped_column(String(128))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FlowSetting(Base):
    """Settings of the ingestion and the analysis, one row per change: the last one is in force
    and the others are its history."""

    __tablename__ = "flow_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor: Mapped[str] = mapped_column(String(64))
    values: Mapped[dict[str, Any]] = mapped_column(JSONB)
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class Calibration(Base):
    """What this machine was measured to do: documents a minute and memory of each step."""

    __tablename__ = "calibrations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    machine: Mapped[dict[str, Any]] = mapped_column(JSONB)
    steps: Mapped[dict[str, Any]] = mapped_column(JSONB)
    seconds: Mapped[float] = mapped_column(Float)


class SourceProposal(Base):
    """A source, or a change of one, offered to the user. Nothing is applied without a click."""

    __tablename__ = "source_proposals"

    id: Mapped[str] = mapped_column(String(160), primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kind: Mapped[str] = mapped_column(String(24))  # source, replace
    title: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    status: Mapped[str] = mapped_column(String(16), default="proposed", server_default="proposed")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
