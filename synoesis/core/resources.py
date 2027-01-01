"""Who may compute now: tokens of memory and places of processor, shared by every program.

The single lock of v0.8 let one task run at a time and the analysis wait behind each collection.
Here a task asks for what it was measured to need. Light ones run side by side, heavy ones only
when the budget allows it. Among those that wait, the order is: the class (1 question of the
analyst, 2 fresh and followed, 3 fresh, 4 backlog, 5 checks), then the group furthest under its
share of the time, then the longest wait. The analysis can always claim its least share.

The state is one small file, read and written under a short file lock. A program that dies
leaves rows whose process is gone: the next reader removes them."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

import psutil
from filelock import FileLock, Timeout

log = logging.getLogger(__name__)
LEDGER = "ledger.json"
SEEN_S = 8.0  # a waiter that no longer shows itself has gone
MEMORY_OF_SHARES_S = 1800.0  # the time used is forgotten by half in this delay
FLOOR_MB = 300  # never under this much free memory on the machine
QUESTION, FOLLOWED, FRESH, BACKLOG, CHECK = 1, 2, 3, 4, 5
TOKENS = "jetons de mémoire pris"
MACHINE = "mémoire disponible insuffisante"
CORES = "processeur occupé"
SHARE = "part de temps"
URGENT = "une tâche plus urgente attend"
BUSY = "registre occupé"  # the machine is so loaded that the ledger itself is late
ALONE = "mémoire de la machine : une étape à la fois"
REASONS = (TOKENS, MACHINE, CORES, SHARE, URGENT, BUSY, ALONE)
# Under this much free memory the system puts the models back on the disk between two batches, and
# three stages side by side read them again at each one: they then take turns.
TIGHT_MB, BIG_MB = 2500, 200
# A busy computer never has a whole model's worth of memory free. What is asked shrinks while the
# task waits: after this delay the floor alone counts, and the system makes the room itself.
PATIENCE_S = 120.0
ASK_S, ASK_MOST_S = 0.5, 2.0  # a background task asks less and less often, under SEEN_S


@dataclass(frozen=True)
class Need:
    task: str
    group: str = "other"
    mb: int = 300
    cores: int = 1
    rank: int = FRESH
    load_mb: int | None = None  # what must still be loaded; the rest is already in memory


@dataclass(frozen=True)
class Budget:
    mb: int = 2000
    cores: int = 4
    shares: dict[str, int] = field(
        default_factory=lambda: {"embed": 20, "analysis": 55, "translate": 15, "other": 10}
    )
    analysis_min: float = 0.4
    floor_mb: int = FLOOR_MB
    alone: bool = False  # the machine is short of memory: one big task at a time


@dataclass
class Row:
    id: str
    pid: int
    born: float
    since: float
    seen: float
    task: str
    group: str
    mb: int
    cores: int
    rank: int

    @classmethod
    def of(cls, need: Need, now: float) -> Row:
        return cls(
            uuid.uuid4().hex, os.getpid(), psutil.Process().create_time(), now, now, need.task,
            need.group, need.mb, need.cores, need.rank,
        )  # fmt: skip


@dataclass
class Ledger:
    held: list[Row] = field(default_factory=list)
    waiting: list[Row] = field(default_factory=list)
    used: dict[str, float] = field(default_factory=dict)  # seconds by group, fading
    used_at: float = 0.0


def available_mb() -> int:
    return int(psutil.virtual_memory().available / 1e6)


def fits(row: Row, held: list[Row], budget: Budget) -> str:
    """Why a task does not fit beside those that run, or nothing. Alone, it always fits: a
    budget too small for one task must slow the work down, not stop it for ever."""
    if not held:
        return ""
    if sum(h.mb for h in held) + row.mb > budget.mb:
        return TOKENS
    if sum(h.cores for h in held) + row.cores > budget.cores:
        return CORES
    if budget.alone and row.mb >= BIG_MB and any(h.mb >= BIG_MB for h in held):
        return ALONE
    return ""


def still_asked(load_mb: int, waited_s: float) -> int:
    return int(load_mb * max(0.0, 1 - waited_s / PATIENCE_S))


def now_on(budget: Budget) -> Budget:
    return replace(budget, alone=available_mb() < TIGHT_MB)


def debt(group: str, ledger: Ledger, budget: Budget) -> float:
    """Time used by a group over its share: the lowest goes first."""
    return ledger.used.get(group, 0.0) / max(1, budget.shares.get(group, 10))


def order(row: Row, ledger: Ledger, budget: Budget) -> tuple[float, float, float]:
    total = sum(ledger.used.values())
    rank = float(row.rank)
    if row.group == "analysis" and rank > FOLLOWED:
        under = total > 60 and ledger.used.get("analysis", 0.0) < budget.analysis_min * total
        if under:
            rank = FOLLOWED - 0.5  # before everything but a question
    return rank, debt(row.group, ledger, budget), row.since


def verdict(row: Row, ledger: Ledger, budget: Budget) -> str:
    """Why `row` must wait, or nothing."""
    if why := fits(row, ledger.held, budget):
        return why
    mine = order(row, ledger, budget)
    for other in ledger.waiting:
        if other.id == row.id or order(other, ledger, budget) >= mine:
            continue
        # Only one that could start: a big task that waits must not stop the small ones, unless
        # it has waited long enough for the room to be kept for it.
        why = fits(other, ledger.held, budget)
        if why == ALONE and row.mb < BIG_MB:
            continue  # it waits for the other big one, a small one takes nothing from it
        if not why or time.time() - other.since > 120:
            return URGENT if order(other, ledger, budget)[0] < mine[0] else SHARE
    return ""


class Places:
    """The ledger of one folder."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._file = folder / LEDGER
        self._lock = FileLock(folder / "ledger.lock", timeout=20)

    def read(self) -> Ledger:
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
            return Ledger(
                [Row(**r) for r in raw["held"]], [Row(**r) for r in raw["waiting"]],
                raw["used"], raw["used_at"],
            )  # fmt: skip
        except (OSError, ValueError, KeyError, TypeError):
            return Ledger()

    def _write(self, ledger: Ledger) -> None:
        draft = self._file.with_suffix(f".{os.getpid()}-{threading.get_ident()}")
        draft.write_text(json.dumps(asdict(ledger)), encoding="utf-8")
        for _ in range(40):
            try:
                draft.replace(self._file)
                return
            except PermissionError:  # Windows: someone is reading it
                time.sleep(0.02)
        draft.unlink(missing_ok=True)
        raise PermissionError(str(self._file))

    def change(self, edit: Callable[[Ledger], Any]) -> Any:
        self.folder.mkdir(parents=True, exist_ok=True)
        with self._lock:
            ledger, now = self.read(), time.time()
            ledger.held = [r for r in ledger.held if alive(r)]
            ledger.waiting = [r for r in ledger.waiting if now - r.seen < SEEN_S and alive(r)]
            fade = 0.5 ** ((now - ledger.used_at) / MEMORY_OF_SHARES_S) if ledger.used_at else 0.0
            ledger.used = {k: v * min(1.0, fade) for k, v in ledger.used.items()}
            ledger.used_at = now
            out = edit(ledger)
            self._write(ledger)
            return out

    def ask(self, row: Row, budget: Budget, load_mb: int) -> str:
        """One try: takes the place and says nothing, or says why not."""
        budget = now_on(budget)

        def edit(ledger: Ledger) -> str:
            row.seen = time.time()
            why = verdict(row, ledger, budget)
            if not why and available_mb() < budget.floor_mb + load_mb:
                why = MACHINE
            ledger.waiting = [w for w in ledger.waiting if w.id != row.id]
            if why:
                # Without the memory of the machine, holding the others back would help nobody.
                if why != MACHINE:
                    ledger.waiting.append(row)
            else:
                ledger.held.append(row)
            return why

        return str(self.change(edit))

    def leave(self, row: Row, seconds: float) -> None:
        def edit(ledger: Ledger) -> None:
            ledger.held = [h for h in ledger.held if h.id != row.id]
            ledger.waiting = [w for w in ledger.waiting if w.id != row.id]
            ledger.used[row.group] = ledger.used.get(row.group, 0.0) + seconds

        for left in range(5, -1, -1):  # a place that is not given back would be lost for all
            try:
                self.change(edit)
                return
            except (Timeout, PermissionError):
                if not left:
                    raise

    def wanted_by(self, row: Row, budget: Budget) -> Row | None:
        """The task for which `row` should step aside: it goes before, and it only lacks the
        room `row` takes."""
        ledger, now, budget = self.read(), time.time(), now_on(budget)
        others = [h for h in ledger.held if h.id != row.id]
        mine = order(row, ledger, budget)
        best = None
        for other in ledger.waiting:
            if now - other.seen >= SEEN_S or not fits(other, ledger.held, budget):
                continue
            if fits(other, others, budget) or order(other, ledger, budget) >= mine:
                continue
            if best is None or other.rank < best.rank:
                best = other
        return best


def alive(row: Row) -> bool:
    try:
        return abs(psutil.Process(row.pid).create_time() - row.born) < 2
    except psutil.Error:
        return False


@dataclass
class Place:
    """A place held by this thread."""

    places: Places
    need: Need
    row: Row
    budget: Callable[[], Budget]
    since: float = field(default_factory=time.monotonic)
    waits: dict[str, float] = field(default_factory=dict)  # seconds by reason
    worked: float = 0.0
    documents: int = 0  # said by the task, for the rates of the health page

    def _ask(self, load_mb: int) -> str:
        try:
            return self.places.ask(self.row, self.budget(), load_mb)
        except (Timeout, PermissionError):
            return BUSY

    def enter(
        self, wait: float = -1, on_wait: Callable[[str], None] | None = None,
        stop: Callable[[], bool] = lambda: False, load_mb: int | None = None,
    ) -> None:  # fmt: skip
        began = time.monotonic()
        least = self.need.mb if self.need.load_mb is None else self.need.load_mb
        load = least if load_mb is None else load_mb
        told: set[str] = set()
        pause = ASK_S
        try:
            while why := self._ask(still_asked(load, time.monotonic() - began)):
                if stop() or 0 <= wait <= time.monotonic() - began:
                    raise Timeout(str(self.places.folder / LEDGER))
                if why not in told:
                    told.add(why)
                    log.info("%s waits: %s", self.need.task, why)
                    if on_wait:
                        on_wait(why)
                before = time.monotonic()
                time.sleep(pause)
                if self.need.rank > QUESTION:
                    pause = min(ASK_MOST_S, pause * 1.3)
                self.waits[why] = self.waits.get(why, 0.0) + time.monotonic() - before
        except BaseException:
            self.places.leave(self.row, 0.0)
            raise
        self.since = time.monotonic()

    def leave(self) -> None:
        seconds = time.monotonic() - self.since
        self.worked += seconds
        self.places.leave(self.row, seconds)
