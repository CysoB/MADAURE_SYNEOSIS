"""Runs one source end to end: connector -> bronze -> processing -> Postgres (+ outbox)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.core.config import Settings, get_settings
from synoesis.core.db import get_engine, session_scope
from synoesis.core.metrics import INGEST_ERRORS, INGEST_ITEMS
from synoesis.core.models import AuditLog, Document, IngestRun, Quarantine, Source
from synoesis.core.storage import ObjectStore
from synoesis.core.telemetry import SYN_SOURCE_ID, SYN_TAINTED, current_trace_id, get_tracer
from synoesis.ingest.connectors.base import (
    RobotsDisallowed,
    RobotsUnreachable,
    build_context,
    quota_for,
)
from synoesis.ingest.core.models import QuarantinedItem, RawItem, SourceConfig, SourceStatus
from synoesis.ingest.core.quota import QuotaExceeded
from synoesis.ingest.core.registry import build_connector
from synoesis.ingest.core.sheet import SIGNAL_KINDS, blocked_reason, complete, missing
from synoesis.processing.dedup import DedupIndex
from synoesis.processing.embeddings import embedder_from_settings
from synoesis.processing.injection import RegexDetector, build_detector
from synoesis.processing.normalize import canonical_url, to_utc
from synoesis.processing.pipeline import (
    PipelineStats,
    PreparedDocument,
    Processor,
    load_dedup_index,
)

log = logging.getLogger(__name__)
PRIMARY_RETRY_AFTER = timedelta(hours=24)
_GN_COUNTRY = {"fr": "FR", "en": "US", "ja": "JP", "ar": "DZ", "es": "ES", "de": "DE"}


class SourceBusyError(RuntimeError):
    """Another process (worker or CLI) is already ingesting this source."""


class IncompleteSheetError(ValueError):
    """The registry sheet lacks a mandatory field: the connector must not run."""


@dataclass
class IngestServices:
    settings: Settings
    store: ObjectStore
    processor: Processor
    transport: httpx.BaseTransport | None = None


def build_services(settings: Settings, store: ObjectStore, defer: bool = False) -> IngestServices:
    """`defer`: no model is loaded here, the « embed » stage of the worker follows."""
    detector = (
        RegexDetector()
        if defer
        else build_detector(
            settings.prompt_guard_enabled,
            settings.prompt_guard_model,
            settings.injection_threshold,
            settings.hf_token.get_secret_value(),
        )
    )
    dedup = DedupIndex(settings.near_dup_threshold, settings.wire_dup_threshold)
    with session_scope() as session:
        load_dedup_index(session, dedup, settings.dedup_lookback_days)
    processor = Processor(embedder_from_settings(settings), detector, dedup, defer)
    return IngestServices(settings, store, processor)


def fallback_config(cfg: SourceConfig) -> SourceConfig | None:
    """The `fallback` written in the registry, and nothing else: a publisher that refuses its
    feed is replaced by another source, never read through an aggregator."""
    if cfg.fallback:
        return cfg.model_copy(update={**cfg.fallback, "fallback": None})
    return None


def google_news_config(cfg: SourceConfig) -> SourceConfig | None:
    """Google News query used as a fallback until v0.4: only kept to replay what it stored."""
    if cfg.kind not in ("rss", "sitemap", "scrape") or cfg.url is None:
        return None
    domain = (cfg.url.host or "").removeprefix("www.")
    language = cfg.language.split("-")[0]
    country = cfg.country or _GN_COUNTRY.get(language, "US")
    return cfg.model_copy(
        update={
            "kind": "google_news",
            "query": f"site:{domain}",
            "hl": "en-US" if language == "en" else language,
            "gl": country,
            "ceid": f"{country}:{language}",
            "url": None,
            "fallback": None,
        }
    )


def _fetch(
    cfg: SourceConfig,
    ctx: Any,
    state: dict[str, Any],
    since: datetime | None,
    manual_urls: list[str] | None,
) -> tuple[list[RawItem], dict[str, Any]]:
    connector = build_connector(cfg, ctx, state)
    for url in manual_urls or []:
        connector.submit(url)  # type: ignore[attr-defined]
    with get_tracer().start_as_current_span("ingest.fetch") as span:
        span.set_attribute("synoesis.channel", cfg.kind)
        items: list[RawItem] = []
        try:
            for item in connector.fetch(since):
                items.append(item)
        except QuotaExceeded as exc:
            # Clean stop: keep what was collected, do not count it as a failure.
            log.info("%s", exc)
            span.set_attribute("synoesis.quota_stop", True)
        return items, connector.state


def fetch_with_fallback(
    cfg: SourceConfig,
    ctx: Any,
    state: dict[str, Any],
    since: datetime | None,
    degrade_after: int,
    manual_urls: list[str] | None = None,
    now: datetime | None = None,
) -> tuple[list[RawItem], dict[str, Any], str | None]:
    """Returns (items, new state, primary error when the fallback served the run)."""
    now = now or datetime.now(UTC)
    fallback = fallback_config(cfg)
    retry_at = state.get("primary_retry_at")
    if fallback and state.get("fallback_active") and retry_at and now.isoformat() < retry_at:
        try:
            items, fb_state = _fetch(fallback, ctx, state.get("fallback_state", {}), since, None)
            return items, {**state, "fallback_state": fb_state}, state.get("primary_error")
        except RobotsDisallowed:
            pass  # the fallback is closed to robots: try the primary channel again now
    try:
        items, new_state = _fetch(cfg, ctx, state, since, manual_urls)
    except RobotsDisallowed:
        raise  # a refusal is not an outage: no detour through another channel
    except Exception as exc:
        failures = int(state.get("failures", 0)) + 1
        if fallback is None or failures < degrade_after:
            raise
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
        log.warning(
            "%s: primary channel failed %d times, using fallback (%s)",
            cfg.id,
            failures,
            fallback.kind,
        )
        try:
            items, fb_state = _fetch(fallback, ctx, state.get("fallback_state", {}), since, None)
        except RobotsDisallowed:
            raise exc from None  # the real cause is the outage of the primary channel
        return (
            items,
            {
                **state,
                "failures": failures,
                "fallback_active": True,
                "primary_error": error,
                "primary_retry_at": (now + PRIMARY_RETRY_AFTER).isoformat(),
                "fallback_state": fb_state,
            },
            error,
        )
    for key in ("failures", "fallback_active", "primary_error", "primary_retry_at"):
        new_state.pop(key, None)
    return items, new_state, None


def config_from_row(row: Source) -> SourceConfig:
    return complete(SourceConfig.model_validate({**row.config, "status": row.status}))


REFUSED, UNREACHABLE, SERVER, LIMITED, CONTENT, OTHER = (
    "refus", "injoignable", "erreur serveur", "limite de débit", "contenu illisible", "autre",
)  # fmt: skip


def failure_kind(exc: BaseException) -> str:
    """What happened, in the words of the screen: a site that is down did not refuse anything."""
    if isinstance(exc, RobotsDisallowed):
        return REFUSED
    if isinstance(exc, RobotsUnreachable | httpx.TransportError):
        return UNREACHABLE
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 429:
            return LIMITED
        if code >= 500:
            return SERVER
        return REFUSED if code in (401, 403, 451) else OTHER
    return CONTENT if isinstance(exc, ValueError) else OTHER


@contextmanager
def _alone(source_id: str) -> Iterator[None]:
    """The worker and a command never collect the same source together. A session lock on a
    connection of its own, without transaction: freed by the database if the program dies."""
    with get_engine().connect().execution_options(isolation_level="AUTOCOMMIT") as line:
        key = func.hashtext(source_id)
        if not line.scalar(select(func.pg_try_advisory_lock(key))):
            raise SourceBusyError(f"source {source_id!r} is already being ingested elsewhere")
        try:
            yield
        finally:
            line.scalar(select(func.pg_advisory_unlock(key)))


def keep_new(session: Session, items: list[RawItem], most: int) -> tuple[list[RawItem], int]:
    """At most `most` articles not seen yet, the latest first, and how many are left for the next
    visit. Those already known cost nothing and may bring a correction: they all pass."""
    if len(items) <= most:
        return items, 0
    urls = {canonical_url(i.url) for i in items}
    query = select(Document.canonical_url).where(Document.canonical_url.in_(urls))
    known = set(session.scalars(query))
    old = [i for i in items if canonical_url(i.url) in known]
    new = [i for i in items if canonical_url(i.url) not in known]
    oldest = datetime.min.replace(tzinfo=UTC)
    new.sort(key=lambda i: to_utc(i.published_at) or oldest, reverse=True)
    return [*new[:most], *old], max(0, len(new) - most)


def run_source(
    cfg: SourceConfig,
    services: IngestServices,
    manual_urls: list[str] | None = None,
    store_lock: AbstractContextManager[Any] | None = None,
) -> PipelineStats:
    """Read, download without any transaction open, then write. `store_lock` protects the index
    of near copies when several sources are collected at once."""
    cfg = complete(cfg)
    if absent := missing(cfg):
        raise IncompleteSheetError(f"source {cfg.id!r} lacks: {', '.join(absent)}")
    with get_tracer().start_as_current_span("ingest.run") as span, _alone(cfg.id):
        span.set_attribute(SYN_SOURCE_ID, cfg.id)
        span.set_attribute(SYN_TAINTED, True)
        return _run(cfg, services, manual_urls, store_lock or nullcontext(), span)


def _run(
    cfg: SourceConfig, services: IngestServices, manual_urls: list[str] | None,
    store_lock: AbstractContextManager[Any], span: Any,
) -> PipelineStats:  # fmt: skip
    from synoesis.flow.settings import current
    from synoesis.flow.sources import METADATA, control_of, weight_of

    settings, started = services.settings, datetime.now(UTC)
    with session_scope() as session:
        row = session.get(Source, cfg.id)
        if row is None:
            raise ValueError(f"source {cfg.id!r} not seeded: run `make seed`")
        state, control = dict(row.fetch_state or {}), control_of(row)
        since = row.last_success_at - timedelta(days=1) if row.last_success_at else None
        seen_before = row.last_success_at is not None
    hold = METADATA if control.mode == "métadonnées" and cfg.kind != "manual" else None
    if hold:  # title, date and link: no page is asked for a text that will not be read
        cfg = cfg.model_copy(update={"fulltext": "metadata_only"})
    quarantined: list[QuarantinedItem] = []
    ctx = build_context(
        settings, services.store, quarantined.append, services.transport,
        quota=quota_for(cfg, settings),
    )  # fmt: skip
    try:
        items, new_state, primary_error = fetch_with_fallback(
            cfg, ctx, state, since, settings.degrade_after_failures, manual_urls
        )
    except Exception as exc:
        with session_scope() as session:
            _record_quarantine(session, quarantined)
            _record_failure(session, cfg.id, exc, settings.degrade_after_failures, started)
        INGEST_ERRORS.labels(cfg.id).inc()
        raise
    finally:
        ctx.http.close()
    follow = current().follow

    def weigh(p: PreparedDocument) -> int:
        return weight_of(
            control.priority, follow, countries=p.countries, language=p.language,
            text=f"{p.title}\n{p.body}",
        )  # fmt: skip

    try:
        with (
            store_lock,
            get_tracer().start_as_current_span("ingest.process"),
            session_scope() as session,
        ):
            items, left = keep_new(session, items, control.max_per_run or cfg.max_items)
            stats = services.processor.process(session, items, cfg, weigh, hold)
            stats.left = left
            if left:  # asked again in full at the next visit: the rest is still to take
                for validator in ("etag", "last_modified"):
                    new_state.pop(validator, None)
            # Nothing known in a full feed: articles may have come and gone between two visits.
            new_state["left"] = left
            # The files of GDELT are always new; the connector itself says what it did not read.
            new_state["gap"] = bool(
                new_state.get("gap_from")
                if cfg.kind == "gdelt_files"
                else seen_before and stats.fetched >= 10 and stats.new == stats.fetched
            )
            new_state.pop("failure_kind", None)
            _record_success(session, cfg.id, new_state, primary_error, stats, quarantined, started)
    except Exception as exc:
        with session_scope() as session:
            _record_failure(session, cfg.id, exc, settings.degrade_after_failures, started)
        INGEST_ERRORS.labels(cfg.id).inc()
        raise
    for outcome in ("new", "duplicate", "updated", "suspected"):
        INGEST_ITEMS.labels(cfg.id, outcome).inc(getattr(stats, outcome))
    span.set_attribute("synoesis.items_new", stats.new)
    log.info(
        "%s: %d fetched, %d new, %d dup, %d updated, %d suspected, %d quarantined, %d left",
        cfg.id, stats.fetched, stats.new, stats.duplicate, stats.updated, stats.suspected,
        len(quarantined), stats.left,
    )  # fmt: skip
    return stats


def _record_success(
    session: Session, source_id: str, state: dict[str, Any], primary_error: str | None,
    stats: PipelineStats, quarantined: list[QuarantinedItem], started: datetime,
) -> None:  # fmt: skip
    now, row = datetime.now(UTC), session.get(Source, source_id)
    assert row is not None
    _record_quarantine(session, quarantined)
    row.fetch_state, row.last_run_at, row.last_success_at = state, now, now
    row.last_error = f"fallback active - primary: {primary_error}" if primary_error else None
    _update_status(session, row, degraded=primary_error is not None)
    session.add(
        IngestRun(
            source_id=source_id, started_at=started, finished_at=now, status="success",
            trace_id=current_trace_id(), items_fetched=stats.fetched, items_new=stats.new,
            items_duplicate=stats.duplicate, items_updated=stats.updated,
            items_suspected=stats.suspected, items_quarantined=len(quarantined),
        )
    )  # fmt: skip


def _record_quarantine(session: Session, items: list[QuarantinedItem]) -> None:
    for q in items:
        session.add(
            Quarantine(source_id=q.source_id, reason=q.reason, raw_ref=q.raw_ref, details=q.details)
        )


def _update_status(session: Session, row: Source, degraded: bool) -> None:
    """Any non-retired source failing repeatedly becomes `degraded` (previous status kept
    in fetch_state); it gets its status back once its primary channel works again."""
    state = dict(row.fetch_state or {})
    if degraded and row.status not in (
        SourceStatus.degraded,
        SourceStatus.retired,
        SourceStatus.paused,
    ):
        row.fetch_state = {**state, "status_before_degraded": row.status}
        row.status = SourceStatus.degraded
        session.add(
            AuditLog(
                actor="system",
                action="source.degraded",
                target=row.id,
                details={"error": row.last_error},
            )
        )
    elif not degraded and row.status == SourceStatus.degraded and "status_before_degraded" in state:
        row.status = state.pop("status_before_degraded")
        row.fetch_state = state
        session.add(
            AuditLog(
                actor="system",
                action="source.recovered",
                target=row.id,
                details={"status": row.status},
            )
        )


def _record_failure(
    session: Session, source_id: str, exc: Exception, degrade_after: int, started: datetime
) -> None:
    row = session.get(Source, source_id)
    if row is None:
        return
    failures = int((row.fetch_state or {}).get("failures", 0)) + 1
    kind = failure_kind(exc)
    row.fetch_state = {**(row.fetch_state or {}), "failures": failures, "failure_kind": kind}
    now = datetime.now(UTC)
    row.last_run_at, row.last_error = now, f"{type(exc).__name__}: {exc}"[:2000]
    if failures >= degrade_after:
        _update_status(session, row, degraded=True)
    session.add(
        IngestRun(
            source_id=source_id, started_at=started, finished_at=now, status="failed",
            error=f"{kind} : {row.last_error}"[:2000], trace_id=current_trace_id(),
        )
    )  # fmt: skip


def runnable_sources(session: Session, source_id: str | None = None) -> list[SourceConfig]:
    query = select(Source).where(Source.status.not_in((SourceStatus.retired, SourceStatus.paused)))
    if source_id:
        query = query.where(Source.id == source_id)
    configs = []
    for row in session.scalars(query):
        if row.kind in SIGNAL_KINDS:  # run by the signals cycle, not by ingest jobs
            continue
        if not isinstance(row.config, dict) or "id" not in row.config:
            continue
        configs.append(config_from_row(row))
    settings = get_settings()
    runnable = []
    for cfg in configs:
        if cfg.kind == "manual":
            continue
        if reason := blocked_reason(cfg, settings):
            log.info("%s not scheduled: %s", cfg.id, reason)
            continue
        runnable.append(cfg)
    return runnable
