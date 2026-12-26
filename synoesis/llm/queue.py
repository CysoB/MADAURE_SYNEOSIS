"""Background work that needs a model, in one persistent queue.

Priorities: 1 analyst and alerts (called directly, never queued), 2 briefs, 3 new documents,
4 backlog, 5 background batches. A refusal (429, reserved quota, network) puts the tasks back
with the time given by the provider; a task is only closed by a result or by an answer that
stays unusable after `MAX_ATTEMPTS`.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from synoesis.core.db import session_scope
from synoesis.core.heavy import give_way
from synoesis.core.models import LLMTask
from synoesis.llm.provider import ProviderUnavailable
from synoesis.llm.quota import llm_priority

log = logging.getLogger(__name__)
BRIEF, NEW, BACKLOG, BATCH = 2, 3, 4, 5
MAX_ATTEMPTS = 3
STALE = timedelta(minutes=30)
DEFAULT_PAUSE = timedelta(minutes=5)
SHORT_PAUSE_S = 120.0


@dataclass(frozen=True)
class QueuedTask:
    id: int
    kind: str
    ref: str
    priority: int
    attempts: int
    payload: dict[str, Any]


@dataclass
class QueueStats:
    done: int = 0
    failed: int = 0
    deferred: int = 0
    calls: int = 0
    paused_until: dict[str, datetime] = field(default_factory=dict)  # kind/priority -> time


# Returns the ids of the tasks it finished; the others go back to the queue.
Handler = Callable[[Sequence[QueuedTask]], Iterable[int]]


def enqueue_tasks(
    session: Session,
    kind: str,
    refs: Iterable[str],
    priority: int,
    payload: dict[str, Any] | None = None,
) -> int:
    """Add tasks; one already open for the same object is left alone."""
    added = 0
    unique = list(dict.fromkeys(refs))
    for start in range(0, len(unique), 500):
        rows = [
            {"kind": kind, "ref": ref, "priority": priority, "payload": payload or {}}
            for ref in unique[start : start + 500]
        ]
        statement = insert(LLMTask).values(rows).on_conflict_do_nothing()
        added += len(session.execute(statement.returning(LLMTask.id)).all())
    return added


def _claim_next(
    kinds: list[str], blocked: set[tuple[str, int]], sizes: dict[str, int]
) -> list[QueuedTask]:
    """Lock the most urgent tasks of one kind (safe with several workers)."""
    now = datetime.now(UTC)
    with session_scope() as session:
        query = (
            select(LLMTask)
            .where(
                LLMTask.status == "pending",
                LLMTask.kind.in_(kinds),
                or_(LLMTask.not_before.is_(None), LLMTask.not_before <= now),
            )
            .order_by(LLMTask.priority, LLMTask.id)
        )
        for kind, priority in blocked:
            query = query.where(~((LLMTask.kind == kind) & (LLMTask.priority >= priority)))
        first = session.scalar(query.limit(1).with_for_update(skip_locked=True))
        if first is None:
            return []
        rows = session.scalars(
            query.where(LLMTask.kind == first.kind, LLMTask.priority == first.priority)
            .limit(sizes.get(first.kind, 1))
            .with_for_update(skip_locked=True)
        ).all()
        for row in rows:
            row.status, row.started_at = "running", now
        return [
            QueuedTask(r.id, r.kind, r.ref, r.priority, r.attempts, dict(r.payload or {}))
            for r in rows
        ]


def _settle(tasks: Sequence[QueuedTask], **values: Any) -> None:
    if tasks:
        with session_scope() as session:
            session.execute(
                update(LLMTask).where(LLMTask.id.in_([t.id for t in tasks])).values(**values)
            )


def release_stale(session: Session, older_than: timedelta = STALE) -> int:
    """Tasks of a process that died go back to the queue."""
    result = session.execute(
        update(LLMTask)
        .where(LLMTask.status == "running", LLMTask.started_at < datetime.now(UTC) - older_than)
        .values(status="pending", started_at=None)
        .returning(LLMTask.id)
    )
    return len(result.all())


def run_queue(
    handlers: dict[str, Handler],
    max_seconds: float,
    batch_sizes: dict[str, int] | None = None,
    max_tasks: int | None = None,
    free: Callable[[], None] | None = None,
) -> QueueStats:
    """Work through the queue, most urgent first, until it is empty, paused or out of time.
    A paused priority also stops the less urgent ones of the same kind, not the others."""
    stats = QueueStats()
    deadline = time.monotonic() + max_seconds
    blocked: dict[tuple[str, int], datetime] = {}
    with session_scope() as session:
        release_stale(session)
    while time.monotonic() < deadline and (max_tasks is None or stats.done < max_tasks):
        give_way(free)
        now = datetime.now(UTC)
        blocked = {key: until for key, until in blocked.items() if until > now}
        tasks = _claim_next(list(handlers), set(blocked), batch_sizes or {})
        if not tasks:
            # A per-minute limit clears in seconds: wait for it rather than for the next run.
            wait = min(((u - now).total_seconds() for u in blocked.values()), default=None)
            if wait is None or wait > min(SHORT_PAUSE_S, deadline - time.monotonic()):
                break
            time.sleep(wait + 0.5)
            continue
        kind, priority = tasks[0].kind, tasks[0].priority
        token = llm_priority.set(priority)
        try:
            finished = set(handlers[kind](tasks))
        except ProviderUnavailable as exc:
            until = exc.retry_at or datetime.now(UTC) + DEFAULT_PAUSE
            _settle(
                tasks,
                status="pending",
                started_at=None,
                not_before=until,
                last_error=str(exc)[:300],
            )
            blocked[(kind, priority)] = until
            stats.deferred += len(tasks)
            stats.paused_until[f"{kind}/{priority}"] = until
            continue
        except BaseException as exc:
            _retry_or_fail(tasks, f"{type(exc).__name__}: {str(exc)[:200]}", stats)
            if not isinstance(exc, Exception):
                raise
            log.exception("%s task(s) of kind %s failed", len(tasks), kind)
            continue
        finally:
            llm_priority.reset(token)
        done = [t for t in tasks if t.id in finished]
        _settle(done, status="done", finished_at=datetime.now(UTC), last_error=None)
        stats.done += len(done)
        _retry_or_fail([t for t in tasks if t.id not in finished], "no usable answer", stats)
    return stats


def _retry_or_fail(tasks: Sequence[QueuedTask], error: str, stats: QueueStats) -> None:
    for task in tasks:
        attempts = task.attempts + 1
        if attempts >= MAX_ATTEMPTS:
            stats.failed += 1
            _settle(
                [task],
                status="failed",
                attempts=attempts,
                finished_at=datetime.now(UTC),
                last_error=error,
            )
        else:
            _settle([task], status="pending", attempts=attempts, started_at=None, last_error=error)


def queue_state(session: Session) -> list[dict[str, Any]]:
    """Open and closed tasks per kind and priority, for the administration screen."""
    day = datetime.now(UTC) - timedelta(hours=24)
    rows = session.execute(
        select(
            LLMTask.kind,
            LLMTask.priority,
            func.count().filter(LLMTask.status == "pending"),
            func.count().filter(LLMTask.status == "running"),
            func.count().filter(LLMTask.status == "done"),
            func.count().filter(LLMTask.status == "failed"),
            func.count().filter(LLMTask.status == "done", LLMTask.finished_at >= day),
            func.min(case((LLMTask.status == "pending", LLMTask.not_before))),
            func.max(case((LLMTask.status == "pending", LLMTask.last_error))),
        )
        .group_by(LLMTask.kind, LLMTask.priority)
        .order_by(LLMTask.priority, LLMTask.kind)
    ).all()
    names = (
        "kind", "priority", "pending", "running", "done", "failed", "done_24h", "next_try_at",
        "last_error",
    )  # fmt: skip
    return [dict(zip(names, row, strict=True)) for row in rows]
