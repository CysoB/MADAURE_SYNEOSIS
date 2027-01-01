"""The keeper: what must go on whatever the user pauses (`python -m synoesis.keeper`).

Backups, alerts, journal, disk limits and the supervisor used to live in the worker: stopping
the collection stopped the backups. They have a program of their own, which loads no model. The
time of the last run of each task is kept on disk: a daily task is due a day after it ran, not a
day after the last start (a machine switched off every night never sent its digest)."""

from __future__ import annotations

import json
import logging
import signal
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from synoesis.core import heartbeat
from synoesis.core.config import Settings, get_settings
from synoesis.core.logging import setup_logging

log = logging.getLogger("synoesis.keeper")
LAST = heartbeat.RUN / "keeper-last.json"
RETRY_S = 600.0  # a daily task that failed is tried again after this, not the next day


@dataclass(frozen=True)
class Task:
    name: str
    every_s: float
    run: Callable[[], object]
    ready: Callable[[], bool] = lambda: True  # not ready: still due, asked again in seconds


def read_last(path: Path = LAST) -> dict[str, float]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in found.items()}
    except (OSError, ValueError, AttributeError):
        return {}


class Keeper:
    def __init__(self, tasks: list[Task], path: Path = LAST, workers: int = 4) -> None:
        self.tasks, self.path, self.workers = tasks, path, workers
        self.last = read_last(path)
        self._busy: set[str] = set()
        self._lock = threading.Lock()

    def due(self, now: float) -> list[Task]:
        with self._lock:
            return [
                t
                for t in self.tasks
                # A clock put back must not silence a task until it catches up.
                if t.name not in self._busy
                and not 0 <= now - self.last.get(t.name, 0.0) < t.every_s
                and t.ready()
            ]

    def run(self, task: Task) -> None:
        began = time.time()
        try:
            log.info("%s: %s", task.name, task.run())
        except Exception as exc:
            log.warning("%s failed: %s", task.name, type(exc).__name__, exc_info=True)
            began -= max(0.0, task.every_s - RETRY_S)
        with self._lock:
            self._busy.discard(task.name)
            self.last[task.name] = began
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.last), encoding="utf-8")

    def loop(self, stop: threading.Event, every: float = 5.0) -> None:
        with ThreadPoolExecutor(self.workers, thread_name_prefix="task") as pool:
            while not stop.is_set():
                for task in self.due(time.time()):
                    with self._lock:
                        self._busy.add(task.name)
                    pool.submit(self.run, task)
                stop.wait(every)


def backup(settings: Settings) -> str:
    from synoesis.alerts.system import raise_alert
    from synoesis.core.db import session_scope
    from synoesis.core.heavy import heavy_task
    from synoesis.maintenance import dump_database

    try:
        with heavy_task("backup", min_available_mb=settings.heavy_need("backup")):
            return dump_database(settings).name
    except Exception as exc:
        with session_scope() as session:
            raise_alert(
                session, settings, "backup", "la sauvegarde a échoué", type(exc).__name__,
                "critical", "failed",
            )  # fmt: skip
        raise


def asked_alert(settings: Settings, sign: Path = heartbeat.RUN / "alert-test") -> bool:
    """`ops alert-test`: proof that the alerts leave while the collection is stopped."""
    from synoesis.alerts.system import raise_alert
    from synoesis.core.db import session_scope

    if not sign.exists():
        return False
    at = datetime.now(UTC)
    with session_scope() as session:
        raise_alert(
            session, settings, "test", "essai des alertes", "Demandé à la main.", "info",
            at.isoformat(),
        )  # fmt: skip
    sign.unlink(missing_ok=True)
    return True


def build_tasks(settings: Settings) -> list[Task]:
    from synoesis.alerts.runner import run_cycle, send_digest
    from synoesis.flow.settings import current
    from synoesis.maintenance import apply_caps, drop_raw
    from synoesis.supervisor import supervise
    from synoesis.system import journal

    day = 24 * 3600.0
    tasks = [
        # The scheduled task of Windows does the same: it also watches the keeper itself.
        Task("supervise", 60, lambda: supervise(settings, but="keeper")),
        Task("alert-test", 30, lambda: asked_alert(settings)),
        Task("journal", 300, lambda: journal(settings)["memory"]["total_mb"]),
        Task("clean", day, lambda: apply_caps(settings)),
        Task("raw-pages", day, lambda: drop_raw(settings, current().raw_days)),
    ]
    if settings.backup_interval_s > 0:
        tasks.append(Task("backup", settings.backup_interval_s, lambda: backup(settings)))
    if settings.alert_interval_s > 0:
        tasks.append(Task("alerts", settings.alert_interval_s, lambda: run_cycle(settings)))
        tasks.append(Task("alert-digest", day, lambda: send_digest(settings)))
    return tasks


def state(path: Path = LAST) -> dict[str, Any]:
    """Last run of each task, for the health page."""
    return {
        name: datetime.fromtimestamp(at, UTC).isoformat("T", "seconds")
        for name, at in sorted(read_last(path).items())
    }


def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    beat = heartbeat.start("keeper", threading.main_thread().is_alive)
    log.info("keeper ready")
    Keeper(build_tasks(settings)).loop(stop)
    beat.set()


if __name__ == "__main__":
    main()
