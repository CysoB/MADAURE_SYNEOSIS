"""Batch runner: local entities, then the model queue. One transaction per document, so that a
failure never blocks the batch."""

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
    pending_records,
)
from synoesis.enrich.tasks import attach_document, batch_sizes
from synoesis.llm.provider import LLMProvider, build_provider
from synoesis.llm.queue import NEW, Handler, enqueue_tasks, run_queue
from synoesis.llm.usage import daily_tokens_left, sql_recorder
from synoesis.processing.embeddings import embedder_from_settings

log = logging.getLogger(__name__)
MIN_TOKENS_PER_DOCUMENT = 2500


def build_enrich_services(
    settings: Settings, provider: LLMProvider | None = None
) -> EnrichServices:
    provider = provider or build_provider(settings, sql_recorder())
    embedder = embedder_from_settings(settings)
    contact = settings.user_agent + (
        f" (contact: {settings.contact_email})" if settings.contact_email else ""
    )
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


def queue_handlers(
    settings: Settings, enricher: Enricher, stats: EnrichStats, provider: LLMProvider
) -> dict[str, Handler]:
    from synoesis.briefs.living import living_brief_handler
    from synoesis.enrich import tasks

    return {
        "claims": tasks.claims_handler(enricher, stats),
        "translate": tasks.translate_handler(provider),
        "classify": tasks.classify_handler(provider),
        "label": tasks.label_handler(provider),
        "brief.watchlist": living_brief_handler(settings, provider),
    }


def run_enrichment(
    settings: Settings,
    services: EnrichServices,
    limit: int,
    claims: bool = True,
    max_seconds: float | None = None,
) -> EnrichStats:
    """Entities of the new documents (local), then the model queue: new documents first, the
    backlog and the background batches with what the quota leaves."""
    deadline = time.monotonic() + max_seconds if max_seconds else None

    def expired() -> bool:
        return deadline is not None and time.monotonic() >= deadline

    enricher = Enricher(services)
    stats = EnrichStats()
    with get_tracer().start_as_current_span("enrich.run"):
        with session_scope() as session:
            entity_ids = _ids(pending_entities(session, limit))
        for doc_id in entity_ids:
            if expired():
                break
            _entities_of(enricher, stats, doc_id)
        if settings.wikidata_enabled and entity_ids:
            _aliases(settings)
        if not claims or expired():
            return stats
        with session_scope() as session:
            records = _ids(pending_records(session))
        for doc_id in records:
            if expired():
                return stats
            attach_document(enricher, stats, doc_id, None)
        with session_scope() as session:
            fresh = pending_claims(
                session, settings.claims_docs_per_run, settings.claims_lookback_days
            )
            enqueue_tasks(session, "claims", [str(d.id) for d in fresh], NEW)
            left = daily_tokens_left(session, settings.llm_daily_token_budget)
        if left < MIN_TOKENS_PER_DOCUMENT:
            log.warning("daily LLM token budget reached: the queue waits")
            stats.errors.append("daily token budget reached")
            return stats
        done = run_queue(
            queue_handlers(settings, enricher, stats, services.extractor.provider),
            deadline - time.monotonic() if deadline else settings.llm_queue_seconds,
            batch_sizes(settings),
        )
        stats.deferred, stats.errors = (
            done.deferred,
            stats.errors + [f"{done.failed} task(s) gave no usable answer"] * bool(done.failed),
        )
        for kind, until in done.paused_until.items():
            log.info("queue %s paused until %s", kind, until.isoformat(timespec="minutes"))
    return stats


def _aliases(settings: Settings) -> None:
    """Names of the linked entities in the other languages. Optional: a refusal is only noted."""
    from synoesis.enrich.names import sync_wikidata_aliases
    from synoesis.enrich.sparql import SparqlClient

    contact = f" (contact: {settings.contact_email})" if settings.contact_email else ""
    try:
        with session_scope() as session:
            sync_wikidata_aliases(session, SparqlClient(settings.user_agent + contact))
    except Exception as exc:
        log.warning("Wikidata aliases not refreshed: %s", type(exc).__name__)


def _entities_of(enricher: Enricher, stats: EnrichStats, doc_id: uuid.UUID) -> None:
    try:
        with (
            get_tracer().start_as_current_span("enrich.entities") as span,
            session_scope() as session,
        ):
            span.set_attribute(SYN_DOCUMENT_ID, str(doc_id))
            document = session.get(Document, doc_id)
            if document is not None:
                stats.documents += 1
                enricher.enrich_entities(session, document, stats)
    except Exception as exc:
        log.exception("entities failed for %s", doc_id)
        stats.errors.append(f"{doc_id}: {type(exc).__name__}: {str(exc)[:160]}")
