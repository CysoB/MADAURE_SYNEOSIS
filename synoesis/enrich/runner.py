"""Batch runner: one transaction per document (a failure never blocks the batch), traced per
document and per step, stopped when the daily LLM token budget is spent."""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import Document
from synoesis.core.telemetry import SYN_DOCUMENT_ID, get_tracer
from synoesis.enrich.claims import ClaimExtractor
from synoesis.enrich.gazetteer import PostgresGazetteer
from synoesis.enrich.geocode import Geocoder
from synoesis.enrich.linking import CachedSearch, EntityLinker, WikidataClient
from synoesis.enrich.ner import GlinerNer
from synoesis.enrich.nli import TransformersNli
from synoesis.enrich.pipeline import (
    Enricher,
    EnrichServices,
    EnrichStats,
    pending_claims,
    pending_entities,
)
from synoesis.llm.provider import LLMProvider, ProviderUnavailable, build_provider
from synoesis.llm.usage import daily_tokens_left, sql_recorder
from synoesis.processing.embeddings import embedder_from_settings

log = logging.getLogger(__name__)
MIN_TOKENS_PER_DOCUMENT = 2500


def build_enrich_services(
    settings: Settings, provider: LLMProvider | None = None
) -> EnrichServices:
    provider = provider or build_provider(settings, sql_recorder())
    embedder = embedder_from_settings(settings)
    contact = f"{settings.user_agent} (contact: {settings.contact_email})"
    wikidata = WikidataClient(contact, settings.wikidata_min_interval_s)
    model_label = "fake" if settings.llm_provider == "fake" else settings.llm_model_light

    def linker(session: Any) -> EntityLinker | None:
        if not settings.wikidata_enabled:
            return None
        return EntityLinker(CachedSearch(session, wikidata), embedder, settings.link_threshold)

    return EnrichServices(
        settings=settings,
        ner=GlinerNer(settings.ner_model, settings.ner_dtype)
        if settings.ner_backend == "gliner"
        else None,
        embedder=embedder,
        extractor=ClaimExtractor(provider, model_label),
        nli=TransformersNli(settings.nli_model, settings.ner_dtype)
        if settings.nli_backend == "transformers"
        else None,
        linker=linker,
        geocoder=lambda session: Geocoder(PostgresGazetteer(session)),
        link_budget=lambda: wikidata.requests < settings.wikidata_max_requests_per_run,
    )


def _ids(documents: list[Document]) -> list[uuid.UUID]:
    return [d.id for d in documents]


def run_enrichment(
    settings: Settings,
    services: EnrichServices,
    limit: int,
    claims: bool = True,
    max_seconds: float | None = None,
) -> EnrichStats:
    """Enrich pending documents; with ``max_seconds``, stop starting new ones after it."""
    deadline = time.monotonic() + max_seconds if max_seconds else None

    def expired() -> bool:
        return deadline is not None and time.monotonic() >= deadline

    tracer = get_tracer()
    enricher = Enricher(services)
    stats = EnrichStats()
    with tracer.start_as_current_span("enrich.run"):
        with session_scope() as session:
            entity_ids = _ids(pending_entities(session, limit))
        for doc_id in entity_ids:
            if expired():
                break
            _run_one(enricher, stats, doc_id, "entities")
        if not claims or expired():
            return stats
        with session_scope() as session:
            claim_ids = _ids(
                pending_claims(session, settings.claims_docs_per_run, settings.claims_lookback_days)
            )
        for doc_id in claim_ids:
            if expired():
                break
            with session_scope() as session:
                left = daily_tokens_left(session, settings.llm_daily_token_budget)
            if left < MIN_TOKENS_PER_DOCUMENT:
                log.warning("daily LLM token budget reached: claim extraction paused")
                stats.errors.append("daily token budget reached")
                break
            _run_one(enricher, stats, doc_id, "claims", left)
    return stats


def _run_one(
    enricher: Enricher, stats: EnrichStats, doc_id: uuid.UUID, step: str, tokens_left: int = 0
) -> None:
    tracer = get_tracer()
    try:
        with tracer.start_as_current_span(f"enrich.{step}") as span, session_scope() as session:
            span.set_attribute(SYN_DOCUMENT_ID, str(doc_id))
            document = session.get(Document, doc_id)
            if document is None:
                return
            stats.documents += 1
            enricher.enrich_entities(session, document, stats)
            if step == "claims":
                for claim in enricher.enrich_claims(session, document, stats, tokens_left):
                    with tracer.start_as_current_span("enrich.event"):
                        enricher.attach(session, claim, stats)
                _translate_new(session, document, stats)
    except ProviderUnavailable as exc:
        # Not marked as done: these documents come back at the next run.
        stats.deferred += 1
        if stats.deferred == 1:
            log.warning("claim extraction deferred: %s", exc)
    except Exception as exc:
        log.exception("enrichment failed for %s", doc_id)
        stats.errors.append(f"{doc_id}: {type(exc).__name__}: {str(exc)[:160]}")


def _translate_new(session, document: Document, stats: EnrichStats) -> None:
    """Interface languages only, and only up to the per-run cap. Original text stays."""
    from synoesis.core.config import get_settings

    settings = get_settings()
    if not settings.translate_on_ingest or stats.translations >= settings.translate_max_per_run:
        return
    language = (document.language or "").lower()
    if language.startswith("fr"):
        return
    from synoesis.analysis.translate import BudgetExceeded, LLMError, ensure_translation

    try:
        rendered = ensure_translation(session, document, settings, "fr")
    except (LLMError, BudgetExceeded):
        stats.errors.append(f"{document.id}: translation unavailable")
        return
    if rendered.get("translated"):
        stats.translations += 1
