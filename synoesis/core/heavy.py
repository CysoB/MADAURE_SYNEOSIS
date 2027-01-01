"""Places for the tasks that load models or fill the memory, whatever program starts them.

`heavy_task` holds a place of `core.resources` for the time of a block, `give_way` lets a more
urgent task pass between two items. What each task did and waited for is noted in
`var/heavy.jsonl`."""

from __future__ import annotations

import functools
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import psutil

from synoesis.core.config import get_settings
from synoesis.core.resources import (
    BACKLOG,
    CHECK,
    FOLLOWED,
    MACHINE,
    QUESTION,
    Budget,
    Need,
    Place,
    Places,
    Row,
    available_mb,
)

__all__ = ["available_mb", "give_way", "heavy_command", "heavy_task", "running"]
log = logging.getLogger(__name__)
FOLDER = Path("var")
JOURNAL = "heavy.jsonl"
LOW_MEMORY = MACHINE
TURN_S = 30.0  # work done before giving way to an ordinary task
RESUME_MB = 0  # to go on with models already loaded
# task -> (group, class, cores). The others: an ordinary background task.
TASKS = {
    "investigation": ("other", QUESTION, 2),
    "backup": ("other", FOLLOWED, 1),
    "enrich": ("analysis", BACKLOG, 2),
    "translate": ("translate", BACKLOG, 2),
    "collecte": ("embed", BACKLOG, 1),
    "bench": ("other", CHECK, 2),
}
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


def budget_in_force() -> Budget:
    from synoesis.flow.capacity import budget

    return budget()


def _places(folder: Path) -> tuple[Places, Callable[[], Budget]]:
    return Places(folder), budget_in_force if folder == FOLDER else Budget


def running(folder: Path = FOLDER) -> str | None:
    """Names of the tasks that hold a place, if any."""
    from synoesis.core.resources import alive

    return ", ".join(sorted({r.task for r in Places(folder).read().held if alive(r)})) or None


def need_of(name: str, mb: int, urgent: bool = False) -> Need:
    group, rank, cores = TASKS.get(name, ("other", BACKLOG, 1))
    return Need(name, group, mb or 300, cores, QUESTION if urgent else rank, mb)


@contextmanager
def heavy_task(
    name: str, folder: Path = FOLDER, wait: float = -1, *, urgent: bool = False,
    min_available_mb: int = 0, on_wait: Callable[[str], None] | None = None,
    need: Need | None = None, stop: Callable[[], bool] = lambda: False,
) -> Iterator[Place]:  # fmt: skip
    """Wait for a place, then hold it."""
    places, budget = _places(folder)
    need = need or need_of(name, min_available_mb, urgent)
    place = Place(places, need, Row.of(need, time.time()), budget)
    place.enter(wait, on_wait, stop)
    _held.place = place
    try:
        yield place
    finally:
        _held.place = None
        place.leave()
        row = {
            "task": name, "pid": os.getpid(), "group": need.group,
            "ended_at": datetime.now(UTC).isoformat("T", "seconds"),
            "seconds": round(place.worked, 1), "documents": place.documents, "peak_mb": peak_mb(),
            "waited": round(sum(place.waits.values()), 1),
            "waits": {k: round(v, 1) for k, v in place.waits.items()},
        }  # fmt: skip
        with (folder / JOURNAL).open("a", encoding="utf-8") as journal:
            journal.write(json.dumps(row, ensure_ascii=False) + "\n")


def give_way(before: Callable[[], None] | None = None) -> bool:
    """Called by long tasks between two items: let the one that goes first pass, then go on.
    `before` frees what the task holds in memory: as its models must then be loaded again, only
    a question of the analyst is worth it."""
    place: Place | None = getattr(_held, "place", None)
    if place is None:
        return False
    other = place.places.wanted_by(place.row, place.budget())
    if other is None:
        return False
    if other.rank != QUESTION and (before or time.monotonic() - place.since < TURN_S):
        return False
    if before:
        before()
    place.leave()
    time.sleep(1.2)  # time for the other one to take the place
    place.row.since = time.time()
    place.enter(load_mb=None if before else RESUME_MB)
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
