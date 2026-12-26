"""One heavy task at a time on this machine, whatever program starts it.

The worker, the command line and the benches each load models. Side by side they fill the
memory, and the database container suffers first. A file lock, freed by the system when a
program dies, makes them wait for each other. The peak memory of each task is noted."""

from __future__ import annotations

import functools
import json
import logging
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import psutil
from filelock import FileLock, Timeout

log = logging.getLogger(__name__)
FOLDER = Path("var")
LOCK, JOURNAL = "heavy.lock", "heavy.jsonl"


def peak_mb() -> int:
    """Highest memory of this program since it started, in MB."""
    memory = psutil.Process().memory_info()
    if peak := getattr(memory, "peak_wset", 0):
        return int(peak / 1e6)
    try:
        import resource
    except ImportError:
        return int(memory.rss / 1e6)
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1000)  # type: ignore[attr-defined,unused-ignore]


@contextmanager
def heavy_task(name: str, folder: Path = FOLDER, wait: float = -1) -> Iterator[None]:
    """Wait for the running heavy task to end, then hold the place."""
    folder.mkdir(parents=True, exist_ok=True)
    lock = FileLock(folder / LOCK)
    try:
        lock.acquire(timeout=0)
    except Timeout:
        log.warning("%s waits: another heavy task is running", name)
        lock.acquire(timeout=wait)
    start = time.monotonic()
    try:
        yield
    finally:
        lock.release()
        row = {
            "task": name, "pid": os.getpid(),
            "ended_at": datetime.now(UTC).isoformat("T", "seconds"),
            "seconds": round(time.monotonic() - start), "peak_mb": peak_mb(),
        }  # fmt: skip
        with (folder / JOURNAL).open("a", encoding="utf-8") as journal:
            journal.write(json.dumps(row) + "\n")


def heavy_command[**P, R](name: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """The same, around a command of the command line."""

    def wrap(function: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(function)
        def run(*args: P.args, **kwargs: P.kwargs) -> R:
            with heavy_task(name):
                return function(*args, **kwargs)

        return run

    return wrap
