"""Batch runner: local entities, then the model queue. One transaction per document, so that a
failure never blocks the batch."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from typing import Any

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.heavy import give_way
from synoesis.core.models import Document
from synoesis.core.telemetry import SYN_DOCUMENT_ID, get_tracer
from synoesis.enrich.claims import ClaimExtractor
from synoesis.enrich.gazetteer import PostgresGazetteer
from synoesis.enrich.geocode import Geocoder
from synoesis.enrich.linking import CachedSearch, EntityLinker, WikidataClient
from synoesis.enrich.ner import build_ner
from synoesis.enrich.nli import build_nli
from synoesis.enrich.pipeline import (
    Enricher,
    EnrichServices,
    EnrichStats,
    pending_entities,
    pending_records,
    pending_rules,
)
from synoesis.enrich.tasks import attach_document, batch_sizes
from synoesis.llm.provider import LLMProvider, build_provider
from synoesis.llm.queue import Handler, QueueStats, run_queue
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
        ner=build_ner(settings) if settings.ner_backend == "gliner" else None,
        embedder=embedder,
        extractor=ClaimExtractor(provider, model_label),
        nli=build_nli(settings) if settings.nli_backend == "transformers" else None,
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
        "classify": tasks.classify_handler(provider),
        "label": tasks.label_handler(provider),
        "retitle": tasks.retitle_handler(provider, enricher.s.embedder),
        "narrative": tasks.narrative_handler(provider),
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
        # Half of the time at most: on a slow machine the later steps must have their turn.
        half = time.monotonic() + max_seconds / 2 if max_seconds and claims else None
        for doc_id in entity_ids:
            if expired() or (half is not None and time.monotonic() >= half):
                break
            give_way()
            _entities_of(enricher, stats, doc_id)
        if settings.wikidata_enabled and entity_ids:
            _aliases(settings)
        if entity_ids:
            _merge(stats)
        if not claims or expired():
            return stats
        with session_scope() as session:
            records = _ids(pending_records(session))
        for doc_id in records:
            if expired():
                return stats
            attach_document(enricher, stats, doc_id, None)
        _rules(enricher, stats, settings.rules_docs_per_run, expired)
        with session_scope() as session:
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


def _rules(enricher: Enricher, stats: EnrichStats, limit: int, expired: Callable[[], bool]) -> None:
    """Claims taken by rules from every document whose entities are known. Only the priority
    ones are then queued for a model."""
    from synoesis.enrich.priority import watchlists
    from synoesis.enrich.tasks import rules_step

    with session_scope() as session:
        ids = _ids(pending_rules(session, limit))
        watched = watchlists(session)
        for row in watched:
            session.expunge(row)
    for doc_id in ids:
        if expired():
            return
        give_way()
        try:
            rules_step(enricher, stats, doc_id, watched)
        except Exception as exc:
            log.exception("rule extraction failed for %s", doc_id)
            stats.errors.append(f"{doc_id}: {type(exc).__name__}: {str(exc)[:160]}")


def run_translations(settings: Settings, max_seconds: float | None = None) -> QueueStats:
    """The local translation queue: its own models, no quota. Memory is given back at the end."""
    from synoesis.enrich.tasks import translate_handler
    from synoesis.processing.translation import TranslationService

    service = TranslationService(settings, embedder=embedder_from_settings(settings))
    try:
        return run_queue(
            {"translate": translate_handler(service, settings.translate_sentences)},
            max_seconds or settings.translate_seconds,
            {"translate": 24},
            free=service.close,
        )
    finally:
        service.close()


def translate_apart(seconds: float) -> str:
    """The same, in a program of its own that ends after `seconds`: the translation library keeps
    part of its memory after each model, and only the end of a program gives it back. It takes
    the heavy place itself."""
    done = subprocess.run(
        [sys.executable, "-m", "synoesis.enrich.cli", "translate", "--seconds", str(seconds)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=0x08000000 if os.name == "nt" else 0,  # no console window
    )  # fmt: skip
    if done.returncode:
        raise RuntimeError(f"translation ended with code {done.returncode}")
    return (done.stdout.strip().splitlines() or [""])[-1]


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


def _merge(stats: EnrichStats) -> None:
    from synoesis.enrich.entity_merge import merge_duplicates

    try:
        with session_scope() as session:
            log.info("entities: %s", merge_duplicates(session))
    except Exception as exc:
        log.exception("duplicate entities not merged")
        stats.errors.append(f"merge: {type(exc).__name__}")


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
