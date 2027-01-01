"""Who is visited next. The collection is not a heavy task: it reads, cleans and sets aside the
copies. The vectors and the analysis come after, in their own queues."""

from __future__ import annotations

import logging
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import Document, Source
from synoesis.flow.capacity import usual_yield, waiting_now
from synoesis.flow.settings import FlowSettings, current
from synoesis.flow.sources import WEIGHT, control_of, plan, slowed
from synoesis.ingest.core.runner import IngestServices, build_services, config_from_row, run_source

log = logging.getLogger(__name__)
PLAN_S = 60.0
MAX_BACKOFF_MIN = 360


@dataclass(frozen=True)
class Visit:
    source_id: str
    weight: int
    minutes: int
    late: float  # 1: due now, 2: one whole turn late


def due(
    rows: list[tuple[Source, int]], backlog: int, limit: int, now: datetime
) -> tuple[list[Visit], int]:
    """Sources to visit now, the priority ones first, then the latest in their turn. Also gives
    how many were slowed by the backlog."""
    out, slow = [], 0
    for row, minutes in rows:
        control = control_of(row)
        paced = slowed(minutes, control.priority, backlog, limit)
        slow += paced > minutes
        failures = int((row.fetch_state or {}).get("failures", 0))
        if failures:  # a site in trouble is left in peace longer and longer
            paced = min(max(paced, MAX_BACKOFF_MIN), paced * 2 ** min(failures, 5))
        since = (now - row.last_run_at) if row.last_run_at else timedelta(days=365)
        late = since.total_seconds() / 60 / paced
        if late >= 1:
            out.append(Visit(row.id, WEIGHT[control.priority], paced, late))
    return sorted(out, key=lambda v: (-v.weight, -min(v.late, 10), v.source_id)), slow


class Collector:
    def __init__(self, settings: Settings, store: Any, stop: threading.Event) -> None:
        self.settings, self.store, self.stop = settings, store, stop
        self.state: dict[str, Any] = {"state": "en pause", "reason": ""}
        self.lock = threading.Lock()  # the index of near copies is shared
        self._services: IngestServices | None = None
        self._making = threading.Lock()
        self._busy: set[str] = set()
        self._guard = threading.Lock()
        self._rows: list[tuple[Source, int]] = []
        self._planned = -1e9
        self._backlog = 0
        self._usual: tuple[float, dict[str, float]] = (-1e9, {})

    @property
    def services(self) -> IngestServices:
        """Made at the first visit: a paused collection holds no index in memory."""
        with self._making:
            if self._services is None:
                self._services = build_services(self.settings, self.store, defer=True)
            return self._services

    def visit(self, source_id: str, manual_urls: list[str] | None = None) -> bool:
        try:
            with session_scope() as session:
                row = session.get(Source, source_id)
                if row is None or (row.status in ("paused", "retired") and not manual_urls):
                    return False
                cfg = config_from_row(row)
            run_source(cfg, self.services, manual_urls, self.lock)
            return True
        except Exception as exc:
            log.warning("source %s failed: %s", source_id, type(exc).__name__)
            return False
        finally:
            with self._guard:
                self._busy.discard(source_id)

    def start(self) -> None:
        threading.Thread(target=self.loop, daemon=True, name="collector").start()

    def loop(self) -> None:
        pool = ThreadPoolExecutor(32, thread_name_prefix="visit")
        while not self.stop.is_set():
            try:
                self.turn(pool)
            except Exception as exc:
                log.exception("collector failed")
                self.state = {"state": "erreur", "reason": type(exc).__name__}
                self.stop.wait(30)
            self.stop.wait(2)
        pool.shutdown(wait=False, cancel_futures=True)

    def closed(self, flow: FlowSettings) -> str:
        if not flow.collect:
            return "collecte en pause"
        if flow.paused(datetime.now()):
            return "plage horaire de pause"
        if shutil.disk_usage(Path.cwd()).free < flow.disk_min_gb * 1e9:
            return f"moins de {flow.disk_min_gb} Go libres sur le disque"
        return ""

    def turn(self, pool: ThreadPoolExecutor) -> None:
        flow = current()
        if why := self.closed(flow):
            self.state = {"state": "en pause", "reason": why}
            self._planned = -1e9
            return
        if time.monotonic() - self._planned > PLAN_S:
            self._read(flow)
        visits, slow = due(self._rows, self._backlog, flow.backlog_limit, datetime.now(UTC))
        over = False
        if flow.collect_per_hour:
            over = self._last_hour() >= flow.collect_per_hour
            if over:  # the followed sources go on: the target is for the rest
                visits = [v for v in visits if v.weight == 2]
        with self._guard:
            free = flow.fetchers - len(self._busy)
            chosen = [v.source_id for v in visits if v.source_id not in self._busy][: max(0, free)]
            self._busy |= set(chosen)
        # Seen as visited until the plan is read again: a source is not taken twice in a row.
        now = datetime.now(UTC)
        for row, _ in self._rows:
            if row.id in chosen:
                row.last_run_at = now
        for source_id in chosen:
            pool.submit(self.visit, source_id)
        self.state = {
            "state": "travaille" if self._busy else "à jour",
            "reason": "débit cible atteint" if over else "",
            "due": len(visits), "running": len(self._busy), "slowed": slow,
            "backlog": self._backlog, "sources": len(self._rows),
        }  # fmt: skip

    def _read(self, flow: FlowSettings) -> None:
        with session_scope() as session:
            if time.monotonic() - self._usual[0] > 1800:
                self._usual = (time.monotonic(), usual_yield(session))
            self._rows = plan(session, flow, self._usual[1])
            for row, _ in self._rows:
                session.expunge(row)
            self._backlog = waiting_now(session)
        self._planned = time.monotonic()

    def _last_hour(self) -> int:
        since = datetime.now(UTC) - timedelta(hours=1)
        query = select(func.count()).select_from(Document).where(Document.collected_at >= since)
        with session_scope(readonly=True) as session:
            return session.scalar(query) or 0
