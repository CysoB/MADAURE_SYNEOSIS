"""Batch runner: local entities, then the model queue. One transaction per document, so that a
failure never blocks the batch."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.heavy import available_mb, give_way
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
    waiting,
)
from synoesis.enrich.tasks import attach_document, batch_sizes
from synoesis.llm.provider import LLMProvider, build_provider
from synoesis.llm.queue import Handler, QueueStats, run_queue
from synoesis.llm.usage import daily_tokens_left, sql_recorder
from synoesis.processing.embeddings import embedder_from_settings

log = logging.getLogger(__name__)
MIN_TOKENS_PER_DOCUMENT = 2500


def build_enrich_services(
    settings: Settings, provider: LLMProvider | None = None, online: bool = False
) -> EnrichServices:
    """`online`: names unknown so far are asked to Wikidata, one a second. The reading leaves
    that to `link_queue`."""
    provider = provider or build_provider(settings, sql_recorder())
    embedder = embedder_from_settings(settings)
    contact = settings.user_agent + (f" (contact: {settings.contact})" if settings.contact else "")
    wikidata = WikidataClient(contact, settings.wikidata_min_interval_s)
    model_label = "fake" if settings.llm_provider == "fake" else settings.llm_model_light

    def linker(session: Any) -> EntityLinker | None:
        if not settings.wikidata_enabled:
            return None
        return EntityLinker(
            CachedSearch(session, wikidata if online else None), embedder, settings.link_threshold
        )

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
    limit: int | None,
    claims: bool = True,
    max_seconds: float | None = None,
    model_queue: bool = True,
) -> EnrichStats:
    """Entities of the new documents, then claims by rules (both local), then the model queue.
    The worker leaves the last part to `run_model_queue`: it waits for the network and must not
    keep the place of the heavy tasks. Without `limit` the pass follows what waits."""
    deadline = time.monotonic() + max_seconds if max_seconds else None

    def expired() -> bool:
        return deadline is not None and time.monotonic() >= deadline

    enricher = Enricher(services)
    stats = EnrichStats()
    rules_limit = settings.rules_docs_per_run
    if limit is None:
        with session_scope(readonly=True) as session:
            wait = waiting(session)
        limit = pass_size(settings, wait["entities"], settings.claims_docs_per_run)
        rules_limit = pass_size(settings, wait["rules"] + limit, rules_limit)
    with get_tracer().start_as_current_span("enrich.run"):
        with session_scope() as session:
            entity_ids = _ids(pending_entities(session, limit))
        # Half of the time at most: on a slow machine the later steps must have their turn.
        half = time.monotonic() + max_seconds / 2 if max_seconds and claims else None
        for doc_id in entity_ids:
            if expired() or (half is not None and time.monotonic() >= half):
                break
            give_way()
            with _timed(stats, "entities"):
                _entities_of(enricher, stats, doc_id)
        # The worker does these two apart, once an hour and outside of the heavy place.
        if model_queue and settings.wikidata_enabled and entity_ids:
            with _timed(stats, "aliases"):
                _aliases(settings)
        if model_queue and entity_ids:
            with _timed(stats, "merge"):
                _merge(stats)
        if not claims or expired():
            return stats
        with session_scope() as session:
            records = _ids(pending_records(session))
        for doc_id in records:
            if expired():
                return stats
            attach_document(enricher, stats, doc_id, None)
        _rules(enricher, stats, rules_limit, expired)
        if model_queue:
            left = deadline - time.monotonic() if deadline else settings.llm_queue_seconds
            run_model_queue(settings, services, left, enricher, stats)
    return stats


def pass_size(settings: Settings, waits: int, most: int, available: int | None = None) -> int:
    """Documents one pass may take: what waits, within the two bounds, and a quarter of it when
    the machine is short of memory."""
    free = available_mb() if available is None else available
    if free < settings.heavy_need("enrich") + 300:
        most = most // 4
    return max(settings.docs_per_run_min, min(waits, most))


@contextmanager
def _timed(stats: EnrichStats, step: str) -> Iterator[None]:
    start = time.monotonic()
    try:
        yield
    finally:
        stats.seconds[step] = round(stats.seconds.get(step, 0.0) + time.monotonic() - start, 2)


def run_model_queue(
    settings: Settings,
    services: EnrichServices,
    max_seconds: float | None = None,
    enricher: Enricher | None = None,
    stats: EnrichStats | None = None,
) -> EnrichStats:
    """The work that needs a language model: network waits and quotas, no local model of its
    own. New documents first, the backlog and the batches with what the quota leaves."""
    enricher, stats = enricher or Enricher(services), stats or EnrichStats()
    with session_scope() as session:
        left = daily_tokens_left(session, settings.llm_daily_token_budget)
    if left < MIN_TOKENS_PER_DOCUMENT:
        log.warning("daily LLM token budget reached: the queue waits")
        stats.errors.append("daily token budget reached")
        return stats
    done = run_queue(
        queue_handlers(settings, enricher, stats, services.extractor.provider),
        settings.llm_queue_seconds if max_seconds is None else max_seconds,
        batch_sizes(settings),
    )
    stats.deferred += done.deferred
    if done.failed:
        stats.errors.append(f"{done.failed} task(s) gave no usable answer")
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
            with _timed(stats, "rules"):
                rules_step(enricher, stats, doc_id, watched)
        except Exception as exc:
            log.exception("rule extraction failed for %s", doc_id)
            stats.errors.append(f"{doc_id}: {type(exc).__name__}: {str(exc)[:160]}")


def run_translations(settings: Settings, max_seconds: float | None = None) -> QueueStats:
    """The local translation queue: its own models, no quota. Memory is given back at the end."""
    from synoesis.enrich.tasks import translate_handler
    from synoesis.flow.settings import current
    from synoesis.processing.translation import TranslationService

    scope = current().translate_scope
    service = TranslationService(settings, embedder=embedder_from_settings(settings))
    try:
        return run_queue(
            {"translate": translate_handler(service, settings.translate_sentences, scope)},
            max_seconds or settings.translate_seconds,
            {"translate": 4 if scope == "texte" else 24},
            free=service.close,
        )
    finally:
        service.close()


def translate_apart(seconds: float) -> str:
    """The same, in a program of its own that ends after `seconds`: the translation library keeps
    part of its memory after each model, and only the end of a program gives it back. It takes
    the heavy place itself."""
    limit = seconds + 1800  # its own time, and a long wait for its place
    try:
        done = subprocess.run(
            [sys.executable, "-m", "synoesis.enrich.cli", "translate", "--seconds", str(seconds)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=limit,
            creationflags=0x08000000 if os.name == "nt" else 0,  # no console window
        )  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"translation stopped after {limit:.0f} s without an end") from exc
    if done.returncode:
        raise RuntimeError(f"translation ended with code {done.returncode}")
    return (done.stdout.strip().splitlines() or [""])[-1]


def _aliases(settings: Settings) -> None:
    """Names of the linked entities in the other languages. Optional: a refusal is only noted."""
    from synoesis.enrich.names import sync_wikidata_aliases
    from synoesis.enrich.sparql import SparqlClient

    contact = f" (contact: {settings.contact})" if settings.contact else ""
    try:
        with session_scope() as session:
            sync_wikidata_aliases(session, SparqlClient(settings.user_agent + contact))
    except Exception as exc:
        log.warning("Wikidata aliases not refreshed: %s", type(exc).__name__)


def tidy_entities(settings: Settings) -> str:
    """Names in the other languages, then the entities that are one."""
    if settings.wikidata_enabled and settings.contact:
        _aliases(settings)
    stats = EnrichStats()
    _merge(stats)
    from synoesis.enrich.relocate import suppose_country

    with session_scope() as session:
        supposed = suppose_country(session)
    return "; ".join(stats.errors) or f"ok, {supposed} country(ies) supposed"


def link_entities(settings: Settings, services: EnrichServices) -> dict[str, int]:
    from synoesis.enrich.link_queue import link_pending

    # Wikidata refuses the programs that give no contact: asking all the same would insist.
    if not settings.wikidata_enabled or not settings.contact:
        return {}
    return link_pending(settings, services.linker)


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
