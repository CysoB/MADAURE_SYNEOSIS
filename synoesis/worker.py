"""Worker: collection, stages of the analysis, API jobs, projections (`flow` holds the rules).

It can run with everything paused: it then holds neither model nor index, and starts to work
within seconds when the application says so. Backups and alerts live in `synoesis.keeper`."""

from __future__ import annotations

import logging
import signal
import threading
from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import Any

import redis
from prometheus_client import start_http_server

from synoesis.analysis.admiralty import recompute as recompute_ratings
from synoesis.core import heartbeat
from synoesis.core.config import Settings, get_settings
from synoesis.core.db import session_scope
from synoesis.core.heavy import heavy_task
from synoesis.core.jobs import get_redis, pop_job, set_status
from synoesis.core.logging import setup_logging
from synoesis.core.storage import MinioObjectStore
from synoesis.core.telemetry import setup_telemetry
from synoesis.flow.collect import Collector
from synoesis.flow.engine import Engine, TranslateLoop, build_stages, closed, write_state
from synoesis.flow.settings import current
from synoesis.forecast.runner import run_cycle as run_forecast
from synoesis.ingest.core.runner import IngestServices, runnable_sources
from synoesis.ingest.core.scheduler import APSchedulerScheduler
from synoesis.keeper import Keeper, Task
from synoesis.projections.weaviate_sync import drain_outbox, reconcile_projection
from synoesis.signals.runner import run_cycle as run_signals

log = logging.getLogger("synoesis.worker")


def handle_job(job: dict[str, Any], collector: Collector) -> str:
    """Asked by a person: done even while the collection is paused."""
    if job["kind"] == "ingest":
        with session_scope() as session:
            ids = [c.id for c in runnable_sources(session, job["payload"].get("source_id"))]
        ok = sum(collector.visit(source_id) for source_id in ids)
        return f"{ok}/{len(ids)} source(s) succeeded"
    if job["kind"] == "manual":
        if not collector.visit("manual-upload", [job["payload"]["url"]]):
            raise RuntimeError("manual upload failed (see worker logs)")
        return "ingested"
    raise ValueError(f"unknown job kind {job['kind']!r}")


_queue_services: list[Any] = []
_link_services: list[Any] = []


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

    if done := recheck(services, current().batch["recheck"]):
        log.info("articles read again: %s", done)


def tidy_once(settings: Settings) -> None:
    from synoesis.enrich.runner import tidy_entities

    log.info("entities tidied: %s", tidy_entities(settings))


def sync_graph(settings: Settings) -> None:
    from synoesis.graph.neo4j_sync import build_driver, drain_graph_outbox

    driver = build_driver(settings)
    try:
        log.info("graph projection: %s change(s)", drain_graph_outbox(settings, driver))
    finally:
        driver.close()


def heavy(name: str, job: Callable[[], object]) -> Callable[[], None]:
    """A job that holds a place of its own among the heavy tasks (see `core.resources`)."""

    def run() -> None:
        least = get_settings().heavy_need(name)
        with heavy_task(name, min_available_mb=least):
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


def _brief(settings: Settings) -> Callable[[], None]:
    return heavy("daily brief", lambda: daily_brief(settings))


def allowed(switch: str) -> bool:
    """Does the user let the collection, or the analysis, work now?"""
    flow = current()
    return bool(getattr(flow, switch)) and not flow.paused(datetime.now())


def periodic(settings: Settings) -> list[Task]:
    """Work of the day that belongs to the analysis. While it is paused, a task stays due."""
    day = 24 * 3600.0
    jobs: list[tuple[str, float, Callable[[], object]]] = [
        ("wikidata", 900, lambda: link_once(settings)),
        ("entities", 3600, lambda: tidy_once(settings)),
        ("living-briefs", 600, lambda: living_briefs(settings)),
        ("llm-models", day, lambda: check_llm(settings)),
        ("forecast", day, lambda: run_forecast(settings)),
        ("novelty", settings.novelty_interval_s, heavy("novelty", lambda: watch_novelty(settings))),
        ("forecast-monthly", day, heavy("monthly forecast", partial(monthly_forecast, settings))),
        ("probation", day, lambda: end_probation(settings)),
        ("reliability", settings.reliability_interval_s, lambda: recompute_ratings(settings)),
        ("daily-brief", settings.brief_interval_s, _brief(settings)),
    ]  # fmt: skip
    tasks = [Task(n, s, job, lambda: allowed("analyse")) for n, s, job in jobs if s > 0]
    often = min(settings.opensky_interval_s, settings.ioda_interval_s)
    return [
        *tasks,
        Task(
            "signals", often, lambda: run_signals(settings),
            lambda: allowed("collect") and current().sensors,
        ),
    ]  # fmt: skip


def main(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    setup_logging(settings.log_level)
    setup_telemetry("synoesis-worker", settings)
    start_http_server(settings.worker_metrics_port, settings.worker_metrics_host)
    redis_client = get_redis(settings.redis_url)
    stop = threading.Event()
    collector = Collector(settings, MinioObjectStore(settings), stop)
    stages = build_stages(settings)
    translation = TranslateLoop(settings, stop)
    other: dict[str, dict[str, Any]] = {}

    def noted(name: str, job: Callable[[], object]) -> Callable[[], None]:
        def run() -> None:
            why = closed(name, current(), datetime.now())
            other[name] = {"state": "en pause" if why else "travaille", "reason": why}
            if why:
                return
            job()
            other[name] = {"state": "à jour", "reason": ""}

        return run

    scheduler = APSchedulerScheduler(max_workers=3)
    every = scheduler.schedule_interval
    every("outbox", settings.outbox_poll_interval_s, lambda: drain_outbox(settings), pool="light")
    every("changes", settings.changes_interval_s, partial(changes_once, settings), pool="light")
    every(
        "recheck", 600, noted("recheck", lambda: recheck_once(collector.services)),
        immediate=False, pool="network",
    )  # fmt: skip
    every("reconcile", 24 * 3600, lambda: log.info("reconcile: %s", reconcile_projection(settings)))
    every(
        "model-queue", settings.llm_queue_interval_s,
        noted("llm", partial(model_queue_once, settings)), immediate=False, pool="network",
    )  # fmt: skip
    if settings.graph_backend == "neo4j":
        every("graph-outbox", 30, partial(sync_graph, settings))

    def tell_state() -> None:
        write_state(
            {
                "collect": collector.state,
                "stages": {
                    **{s.name: {**s.state, "failed": len(s.failed)} for s in stages},
                    "translate": translation.state, **other,
                },
            }
        )  # fmt: skip

    every("state", 5, tell_state, pool="light")
    scheduler.start()
    collector.start()
    Engine(stages, stop).start()
    translation.start()
    tasks = Keeper(periodic(settings), heartbeat.RUN / "worker-last.json", workers=2)
    threading.Thread(target=tasks.loop, args=(stop,), daemon=True, name="periodic").start()

    # Beats while the main loop lives: the other threads go on for a while without it.
    beat = heartbeat.start("worker", threading.main_thread().is_alive)
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    log.info("worker ready")
    while not stop.is_set():
        serve_one(redis_client, collector, settings, stop)
    beat.set()
    scheduler.shutdown()


if __name__ == "__main__":
    main()
