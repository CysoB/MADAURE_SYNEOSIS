"""One heavy task at a time on this machine, whatever program starts it.

The worker, the command line and the benches each load models. Side by side they fill the
memory, and the database container suffers first. A file lock, freed by the system when a
program dies, makes them wait for each other. The peak memory of each task is noted."""

from __future__ import annotations

import functools
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

import psutil
from filelock import FileLock, Timeout

from synoesis.core.config import get_settings

log = logging.getLogger(__name__)
FOLDER = Path("var")
LOCK, JOURNAL, HOLDER, WAITERS = "heavy.lock", "heavy.jsonl", "heavy.holder", "heavy.wait"
LOW_MEMORY = "mémoire disponible insuffisante"
FRESH_S = 6.0
TURN_S = 30.0  # work done before giving way to an ordinary task
RESUME_MB = 300  # to go on with models already loaded
_held = threading.local()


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


def available_mb() -> int:
    return int(psutil.virtual_memory().available / 1e6)


def running(folder: Path = FOLDER) -> str | None:
    """Name of the task that holds the place, if any."""
    lock = FileLock(folder / LOCK)
    try:
        lock.acquire(timeout=0)
    except Timeout:
        try:
            return str(json.loads((folder / HOLDER).read_text(encoding="utf-8"))["task"])
        except (OSError, ValueError, KeyError):
            return "tâche inconnue"
    except OSError:
        return None
    lock.release()
    return None


def _waiting(folder: Path, urgent_only: bool = False) -> bool:
    """Is another task waiting? A sign older than a few seconds is one of a dead program."""
    for sign in (folder / WAITERS).glob("*.urgent" if urgent_only else "*"):
        try:
            if time.time() - sign.stat().st_mtime < FRESH_S:
                return True
        except OSError:
            continue
    return False


def _older(folder: Path, since: float) -> bool:
    """Has another task been waiting for longer? Many short collections would starve it."""
    for sign in (folder / WAITERS).glob("*.normal"):
        try:
            fresh = time.time() - sign.stat().st_mtime < FRESH_S
            if fresh and float(sign.read_text(encoding="utf-8") or "inf") < since:
                return True
        except (OSError, ValueError):
            continue
    return False


def _take_away(sign: Path) -> None:
    """Windows refuses while another program reads the file: that reader is done in an instant,
    and a sign left behind is ignored once its program has ended."""
    for _ in range(20):
        try:
            sign.unlink(missing_ok=True)
            return
        except PermissionError:
            time.sleep(0.05)
    log.warning("waiting sign not removed: %s", sign.name)


def _acquire(
    lock: FileLock, name: str, folder: Path, wait: float, urgent: bool,
    min_available_mb: int, on_wait: Callable[[str], None] | None,
) -> None:  # fmt: skip
    """Take the place when it is free, when memory allows it, and after an urgent task."""
    started, since, told = time.monotonic(), time.time(), set[str]()
    suffix = "urgent" if urgent else "normal"
    sign = folder / WAITERS / f"{os.getpid()}-{threading.get_ident()}.{suffix}"
    try:
        while True:
            reason = ""
            if min_available_mb and available_mb() < min_available_mb:
                reason = LOW_MEMORY
            elif not urgent and _waiting(folder, urgent_only=True):
                reason = "une enquête attend"
            elif not urgent and _older(folder, since):
                reason = "une tâche attend depuis plus longtemps"
            else:
                try:
                    lock.acquire(timeout=0)
                    return
                except Timeout:
                    reason = f"tâche en cours : {running(folder) or 'autre programme'}"
            if 0 <= wait <= time.monotonic() - started:
                raise Timeout(str(folder / LOCK))
            if reason not in told:
                told.add(reason)
                log.warning("%s waits: %s", name, reason)
                if on_wait:
                    on_wait(reason)
            # Without the memory to start, asking the others to leave would only slow them down.
            if urgent or reason != LOW_MEMORY:
                sign.parent.mkdir(exist_ok=True)
                with suppress(PermissionError):  # being read: written again in half a second
                    sign.write_text(repr(since), encoding="utf-8")
            else:
                _take_away(sign)
            time.sleep(0.5)
    finally:
        _take_away(sign)


@contextmanager
def heavy_task(
    name: str, folder: Path = FOLDER, wait: float = -1, *, urgent: bool = False,
    min_available_mb: int = 0, on_wait: Callable[[str], None] | None = None,
) -> Iterator[None]:  # fmt: skip
    """Wait for the running heavy task to end, then hold the place."""
    folder.mkdir(parents=True, exist_ok=True)
    lock = FileLock(folder / LOCK)
    asked = time.monotonic()
    _acquire(lock, name, folder, wait, urgent, min_available_mb, on_wait)
    _held.waited = time.monotonic() - asked
    _note_holder(name, folder)
    _held.place = (lock, name, folder, min_available_mb)
    start = _held.since = time.monotonic()
    try:
        yield
    finally:
        _held.place = None
        lock.release()
        row = {
            "task": name, "pid": os.getpid(),
            "ended_at": datetime.now(UTC).isoformat("T", "seconds"),
            "seconds": round(time.monotonic() - start), "peak_mb": peak_mb(),
            "waited": round(_held.waited, 1),  # before the start and at each turn given
        }  # fmt: skip
        with (folder / JOURNAL).open("a", encoding="utf-8") as journal:
            journal.write(json.dumps(row) + "\n")


def _note_holder(name: str, folder: Path) -> None:
    holder = {"task": name, "pid": os.getpid(), "since": datetime.now(UTC).isoformat()}
    (folder / HOLDER).write_text(json.dumps(holder), encoding="utf-8")


def give_way(before: Callable[[], None] | None = None) -> bool:
    """Called by long tasks between two items: let the ones that wait pass, then go on.
    `before` frees what the task holds in memory."""
    place = getattr(_held, "place", None)
    if place is None or not _waiting(place[2]):
        return False
    short_turn = time.monotonic() - getattr(_held, "since", 0.0) < TURN_S
    # A task that must empty its memory to give way has a short pass: only an investigation
    # stops it. Loading its models again for each collection took more time than its work.
    if (short_turn or before) and not _waiting(place[2], urgent_only=True):
        return False
    if before:
        before()
    lock, name, folder, least = place
    left = time.monotonic()
    lock.release()
    time.sleep(1.2)  # time for the others to take the place
    # What `before` freed must be loaded again; otherwise the models are still in memory.
    needed = least if before else min(least, RESUME_MB)
    _acquire(lock, name, folder, -1, False, needed, None)
    _held.since = time.monotonic()
    _held.waited = getattr(_held, "waited", 0.0) + _held.since - left
    _note_holder(name, folder)
    return True


def heavy_command[**P, R](name: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """The same, around a command of the command line."""

    def wrap(function: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(function)
        def run(*args: P.args, **kwargs: P.kwargs) -> R:
            with heavy_task(name, min_available_mb=get_settings().heavy_need(name)):
                return function(*args, **kwargs)

        return run

    return wrap
