"""Periodic jobs of the worker. The visits of the sources are decided by `flow.collect`, from the
freshness asked for, and no longer by one cron line each."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from apscheduler.schedulers.background import BackgroundScheduler

log = logging.getLogger(__name__)


class Scheduler(Protocol):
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
