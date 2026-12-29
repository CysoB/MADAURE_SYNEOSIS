"""Scheduling interface. v0.1 uses APScheduler in the worker; Airflow can replace it later
behind the same interface (see docs/DECISIONS.md)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Protocol

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.core.models import Document
from synoesis.ingest.core.models import SourceConfig

log = logging.getLogger(__name__)
FEEDS = ("rss", "google_news", "sitemap")


BUSY = 20  # documents a day from which an outlet deserves an hourly reading


def recent_yield(session: Session) -> dict[str, int]:
    """Documents a day of each source, over two days."""
    since = datetime.now(UTC) - timedelta(days=2)
    query = select(Document.source_id, func.count()).where(Document.collected_at >= since)
    return {str(i): n // 2 for i, n in session.execute(query.group_by(Document.source_id))}


def tightened(configs: Sequence[SourceConfig], daily: dict[str, int]) -> list[SourceConfig]:
    """Shorter waits where freshness counts, inside the quota of the source. An unchanged feed
    answers 304 and costs nothing. A sheet that already asks for more is left alone."""
    out = []
    for cfg in configs:
        minute, hours, *_ = cfg.schedule.split()
        if cfg.kind in FEEDS and minute.isdigit() and hours.startswith(("*", "*/")):
            first, quota = int(minute), cfg.quota_value or 0
            enough = cfg.quota_period == "day" and quota >= 100
            if cfg.source_kind == "agence" and enough:
                half = sorted({first % 30, first % 30 + 30})
                cfg = cfg.model_copy(update={"schedule": f"{half[0]},{half[1]} * * * *"})
            elif hours != "*" and daily.get(cfg.id, 0) >= BUSY and enough:
                cfg = cfg.model_copy(update={"schedule": f"{first} * * * *"})
        out.append(cfg)
    return out


class Scheduler(Protocol):
    def schedule_source(self, cfg: SourceConfig, job: Callable[[], object]) -> None: ...
    def schedule_interval(
        self, name: str, seconds: float, job: Callable[[], object], *, immediate: bool = True,
        pool: str = "default",
    ) -> None: ...  # fmt: skip
    def start(self) -> None: ...
    def shutdown(self) -> None: ...


class APSchedulerScheduler:
    def __init__(self, max_workers: int = 4) -> None:
        self._scheduler = BackgroundScheduler(
            timezone="UTC",
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 3 * 3600},
            executors={
                "default": {"type": "threadpool", "max_workers": max_workers},
                # Never waits for the place of the heavy tasks: the watch goes on meanwhile.
                "light": {"type": "threadpool", "max_workers": 2},
                # Waits for the language models and Wikidata: no local model of its own.
                "network": {"type": "threadpool", "max_workers": 2},
            },
        )

    def schedule_source(self, cfg: SourceConfig, job: Callable[[], object]) -> None:
        self._scheduler.add_job(
            job,
            CronTrigger.from_crontab(cfg.schedule, timezone="UTC"),
            id=f"source:{cfg.id}",
            replace_existing=True,
        )

    def schedule_interval(
        self, name: str, seconds: float, job: Callable[[], object], *, immediate: bool = True,
        pool: str = "default",
    ) -> None:  # fmt: skip
        # None would add the job paused, and it would never run.
        next_run = datetime.now(UTC) + timedelta(seconds=0 if immediate else seconds)
        self._scheduler.add_job(
            job,
            "interval",
            seconds=seconds,
            id=name,
            replace_existing=True,
            next_run_time=next_run,
            executor=pool,
        )

    def start(self) -> None:
        self._scheduler.start()
        log.info("scheduler started with %d job(s)", len(self._scheduler.get_jobs()))

    def shutdown(self) -> None:
        self._scheduler.shutdown(wait=False)
