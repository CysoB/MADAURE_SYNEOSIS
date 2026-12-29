"""Worker: scheduled ingestion, API jobs (ingest runs, manual uploads), outbox projection
and nightly reconciliation. Ingestion runs are serialized (the dedup index is shared)."""

from __future__ import annotations

import logging
import signal
import threading
import time
from collections.abc import Callable
from functools import partial
from typing import Any

import redis
from prometheus_client import start_http_server

from synoesis.alerts.runner import run_cycle as run_alerts
from synoesis.alerts.runner import send_digest
from synoesis.analysis.admiralty import recompute as recompute_ratings
from synoesis.core import heartbeat
from synoesis.core.config import Settings, get_settings
from synoesis.core.db import session_scope
from synoesis.core.heavy import heavy_task
from synoesis.core.jobs import get_redis, pop_job, set_status
from synoesis.core.logging import setup_logging
from synoesis.core.models import Source
from synoesis.core.storage import MinioObjectStore
from synoesis.core.telemetry import setup_telemetry
from synoesis.forecast.runner import run_cycle as run_forecast
from synoesis.ingest.core.models import SourceConfig
from synoesis.ingest.core.runner import (
    IngestServices,
    build_services,
    config_from_row,
    run_source,
    runnable_sources,
)
from synoesis.ingest.core.scheduler import (
    APSchedulerScheduler,
    Scheduler,
    recent_yield,
    tightened,
)
from synoesis.maintenance import apply_caps
from synoesis.models.client import ensure_service
from synoesis.projections.weaviate_sync import drain_outbox, reconcile_projection
from synoesis.signals.runner import run_cycle as run_signals
from synoesis.system import journal

log = logging.getLogger("synoesis.worker")
_ingest_lock = threading.Lock()


def safe_run(
    cfg: SourceConfig, services: IngestServices, manual_urls: list[str] | None = None
) -> bool:
    with _ingest_lock:
        try:
            least = get_settings().heavy_need("collecte")
            place = partial(heavy_task, "collecte", min_available_mb=least)
            run_source(cfg, services, manual_urls, place)
        except Exception as exc:
            log.warning("source %s failed: %s", cfg.id, exc)
            return False
    return True


def schedule_all(scheduler: Scheduler, services: IngestServices) -> None:
    with session_scope() as session:
        configs = runnable_sources(session)
        if services.settings.freshness_schedule:
            configs = tightened(configs, recent_yield(session))
    for cfg in configs:
        scheduler.schedule_source(cfg, partial(safe_run, cfg, services))


def handle_job(job: dict[str, Any], services: IngestServices) -> str:
    if job["kind"] == "ingest":
        with session_scope() as session:
            configs = runnable_sources(session, job["payload"].get("source_id"))
        ok = sum(safe_run(cfg, services) for cfg in configs)
        return f"{ok}/{len(configs)} source(s) succeeded"
    if job["kind"] == "manual":
        with session_scope() as session:
            row = session.get(Source, "manual-upload")
            if row is None:
                raise ValueError("manual-upload source not seeded")
            cfg = config_from_row(row)
        if not safe_run(cfg, services, [job["payload"]["url"]]):
            raise RuntimeError("manual upload failed (see worker logs)")
        return "ingested"
    raise ValueError(f"unknown job kind {job['kind']!r}")


_enrich_services: list[Any] = []
_queue_services: list[Any] = []
_link_services: list[Any] = []


def enrich_once(settings: Settings) -> None:
    """Incremental enrichment of new documents (models load on the first run only)."""
    from synoesis.enrich.runner import build_enrich_services, run_enrichment

    if not _enrich_services:
        _enrich_services.append(build_enrich_services(settings))
    stats = run_enrichment(
        settings, _enrich_services[0], None, max_seconds=settings.enrich_seconds, model_queue=False
    )
    log.info("enrichment: %s", stats)


def model_queue_once(settings: Settings) -> None:
    """The queue of the language models, beside the heavy tasks: it mostly waits."""
    from synoesis.enrich.runner import build_enrich_services, run_model_queue

    if not _queue_services:
        _queue_services.append(build_enrich_services(settings))
    stats = run_model_queue(settings, _queue_services[0])
    if stats.calls or stats.errors:
        log.info("model queue: %s", stats)


def link_once(settings: Settings) -> None:
    from synoesis.enrich.runner import build_enrich_services, link_entities

    if not _link_services:
        _link_services.append(build_enrich_services(settings, online=True))
    if found := link_entities(settings, _link_services[0]):
        log.info("Wikidata: %s", found)


def changes_once(settings: Settings) -> None:
    from synoesis.projections.changes import follow_changes

    if done := follow_changes(settings):
        log.info("changes followed: %s", done)


def recheck_once(services: IngestServices) -> None:
    from synoesis.ingest.core.recheck import recheck

    if done := recheck(services, services.settings.recheck_per_run):
        log.info("articles read again: %s", done)


def tidy_once(settings: Settings) -> None:
    from synoesis.enrich.runner import tidy_entities

    log.info("entities tidied: %s", tidy_entities(settings))


def translate_once(settings: Settings) -> str:
    from synoesis.enrich.runner import translate_apart

    return translate_apart(settings.translate_seconds)


def sync_graph(settings: Settings) -> None:
    from synoesis.graph.neo4j_sync import build_driver, drain_graph_outbox

    driver = build_driver(settings)
    try:
        log.info("graph projection: %s change(s)", drain_graph_outbox(settings, driver))
    finally:
        driver.close()


# Models, NLI and pg_dump never run side by side: the machine has little memory to spare.
_heavy = threading.Lock()


def heavy(name: str, job: Callable[[], object]) -> Callable[[], None]:
    """One heavy job at a time. A job that finds the place taken waits for its turn."""

    def run() -> None:
        least = get_settings().heavy_need(name)
        with _heavy, heavy_task(name, min_available_mb=least):
            log.info("%s: %s", name, job())

    return run


def living_briefs(settings: Settings) -> int:
    from synoesis.briefs.living import enqueue_changed

    with session_scope() as session:
        return enqueue_changed(session, settings)


def watch_novelty(settings: Settings) -> dict[str, Any]:
    from synoesis.analysis import media_map, narratives, weak_signals
    from synoesis.llm.queue import BATCH, enqueue_tasks
    from synoesis.processing.embeddings import embedder_from_settings
    from synoesis.signals import sentinel

    out: dict[str, Any] = {}
    for name, step in (("signals", weak_signals.detect), ("narratives", narratives.compute)):
        with session_scope() as session:
            out[name] = step(session)
    with session_scope() as session:
        out["media"] = media_map.compute(session, embedder_from_settings(settings))
    with session_scope() as session:
        enqueue_tasks(session, "narrative", narratives.untitled(session), BATCH)
    return {**out, "imagery": sentinel.run(settings)}


def end_probation(settings: Settings) -> list[str]:
    """Sources whose history meets the criteria. Said at once: one click refuses the exit."""
    from synoesis.alerts.system import raise_alert
    from synoesis.ingest.core.probation_exit import release

    with session_scope() as session:
        done = release(session)
        for source_id in done:
            raise_alert(
                session, settings, "probation_exit", f"{source_id} quitte la probation",
                "Tous les critères sont remplis. Sources permet de refuser en un clic.",
                "info", source_id, "sources",
            )  # fmt: skip
        return done


def monthly_forecast(settings: Settings) -> dict[str, Any]:
    from synoesis.forecast.monthly import run_monthly

    return run_monthly(MinioObjectStore(settings), settings.user_agent)


def scheduled_backup(settings: Settings) -> str:
    from synoesis.alerts.system import raise_alert
    from synoesis.maintenance import dump_database, newest_automatic

    # Each start of the worker comes here: a few restarts must not push out a week of backups.
    last = newest_automatic()
    if last and time.time() - last.stat().st_mtime < settings.backup_interval_s * 0.8:
        return f"{last.name} (récente)"
    try:
        return dump_database(settings).name
    except Exception as exc:
        with session_scope() as session:
            raise_alert(
                session, settings, "backup", "la sauvegarde a échoué", type(exc).__name__,
                "critical", "failed",
            )  # fmt: skip
        raise


def check_llm(settings: Settings) -> dict[str, bool]:
    from synoesis.llm.provider import check_models

    return check_models(settings)


def daily_brief(settings: Settings) -> None:
    from synoesis.api.deps import light_verifier
    from synoesis.briefs.daily import regenerate
    from synoesis.llm.provider import build_provider
    from synoesis.llm.queue import BRIEF
    from synoesis.llm.quota import llm_priority
    from synoesis.llm.usage import sql_recorder

    llm_priority.set(BRIEF)
    brief = regenerate(settings, build_provider(settings, sql_recorder()), light_verifier())
    log.info("daily brief: %s fact(s)", len(brief.facts) if brief else "already running")


def serve_one(
    client: redis.Redis, services: Any, settings: Settings, stop: threading.Event
) -> None:
    """One job of the API, if any. A queue that does not answer is asked again: the scheduled
    work must not stop with it (seen on 2026-12-28 after 17 hours)."""
    try:
        job = pop_job(client, timeout_s=2)
        if job is None:
            return
        set_status(client, job["id"], "running")
    except (redis.RedisError, OSError) as exc:
        log.warning("job queue does not answer: %s", type(exc).__name__)
        stop.wait(5)
        return
    try:
        detail = handle_job(job, services)
        drain_outbox(settings)
        state = "done"
    except Exception as exc:
        log.exception("job %s failed", job["id"])
        state, detail = "failed", f"{type(exc).__name__}: {exc}"
    try:
        set_status(client, job["id"], state, detail)
    except (redis.RedisError, OSError) as exc:
        log.warning("state of job %s not written: %s", job["id"], type(exc).__name__)


def main(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    setup_logging(settings.log_level)
    setup_telemetry("synoesis-worker", settings)
    start_http_server(settings.worker_metrics_port, settings.worker_metrics_host)
    ensure_service()
    services = build_services(settings, MinioObjectStore(settings))
    redis_client = get_redis(settings.redis_url)

    scheduler = APSchedulerScheduler(max_workers=3)
    schedule_all(scheduler, services)
    scheduler.schedule_interval("registry-refresh", 600, lambda: schedule_all(scheduler, services))
    scheduler.schedule_interval(
        "outbox", settings.outbox_poll_interval_s, lambda: drain_outbox(settings), pool="light"
    )
    scheduler.schedule_interval(
        "changes", settings.changes_interval_s, partial(changes_once, settings), pool="light"
    )
    if settings.recheck_per_run > 0:
        scheduler.schedule_interval(
            "recheck", 600, partial(recheck_once, services), immediate=False, pool="network"
        )
    scheduler.schedule_interval(
        "reconcile", 24 * 3600, lambda: log.info("reconcile: %s", reconcile_projection(settings))
    )
    if settings.enrich_interval_s > 0:
        scheduler.schedule_interval(
            "enrich",
            settings.enrich_interval_s,
            heavy("enrich", partial(enrich_once, settings)),
            immediate=False,
        )
        scheduler.schedule_interval(
            "model-queue", settings.llm_queue_interval_s, partial(model_queue_once, settings),
            immediate=False, pool="network",
        )  # fmt: skip
        scheduler.schedule_interval(
            "wikidata", 900, partial(link_once, settings), immediate=False, pool="network"
        )
        scheduler.schedule_interval("entities", 3600, partial(tidy_once, settings), immediate=False)
        scheduler.schedule_interval(
            "translate",
            settings.translate_interval_s,
            lambda: log.info("translate: %s", translate_once(settings)),
            immediate=False,
        )
        scheduler.schedule_interval(
            "living-briefs", 600, lambda: log.info("living briefs: %s", living_briefs(settings))
        )
    scheduler.schedule_interval(
        "llm-models", 24 * 3600, lambda: log.info("models served: %s", check_llm(settings))
    )
    if settings.backup_interval_s > 0:
        scheduler.schedule_interval(
            "backup",
            settings.backup_interval_s,
            heavy("backup", partial(scheduled_backup, settings)),
        )
    scheduler.schedule_interval(
        "journal", 300, lambda: journal(settings), immediate=False, pool="light"
    )
    scheduler.schedule_interval(
        "clean", 24 * 3600, lambda: log.info("disk limits: %s", apply_caps(settings))
    )
    if settings.graph_backend == "neo4j":
        scheduler.schedule_interval("graph-outbox", 30, partial(sync_graph, settings))
    if settings.alert_interval_s > 0:
        scheduler.schedule_interval(
            "alerts",
            settings.alert_interval_s,
            lambda: log.info("alerts: %s", run_alerts(settings)),
            pool="light",
        )
        scheduler.schedule_interval(
            "alert-digest",
            24 * 3600,
            lambda: log.info("alert digest: %s", send_digest(settings)),
            immediate=False,  # a restart must not send the digest again
        )
    scheduler.schedule_interval(
        "forecast",
        24 * 3600,
        lambda: log.info("forecast: %s", run_forecast(settings)),
    )
    scheduler.schedule_interval(
        "novelty",
        settings.novelty_interval_s,
        heavy("novelty", partial(watch_novelty, settings)),
        immediate=False,
    )
    scheduler.schedule_interval(
        "forecast-monthly",
        24 * 3600,
        heavy("monthly forecast", partial(monthly_forecast, settings)),
        immediate=False,
    )
    scheduler.schedule_interval(
        "probation", 24 * 3600, lambda: log.info("probation ended: %s", end_probation(settings))
    )
    if settings.reliability_interval_s > 0:
        scheduler.schedule_interval(
            "reliability",
            settings.reliability_interval_s,
            lambda: log.info("reliability: %s", recompute_ratings(settings)),
        )
    if settings.brief_interval_s > 0:
        scheduler.schedule_interval(
            "daily-brief",
            settings.brief_interval_s,
            heavy("daily brief", partial(daily_brief, settings)),
            immediate=False,
        )
    scheduler.schedule_interval(
        "signals",
        min(settings.opensky_interval_s, settings.ioda_interval_s),
        lambda: log.info("signals: %s", run_signals(settings)),
    )
    scheduler.start()

    stop = threading.Event()
    # Beats while the main loop lives: the other threads go on for a while without it.
    beat = heartbeat.start("worker", threading.main_thread().is_alive)
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    log.info("worker ready")
    while not stop.is_set():
        serve_one(redis_client, services, settings, stop)
    beat.set()
    scheduler.shutdown()


if __name__ == "__main__":
    main()
