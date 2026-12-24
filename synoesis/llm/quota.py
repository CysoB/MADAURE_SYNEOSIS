"""Real quota of each model, read from the headers of its own responses.

Groq limits every model separately and refills requests continuously ("reset 14m24s" is the
time to earn one request back when the limit is 100 a day). The state is stored in
`llm_model_state`, so that the API and the worker, which share the key, share it too.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from synoesis.llm.ratelimit import parse_duration

log = logging.getLogger(__name__)
DAY_S = 86_400.0
# 1 analyst answers and alerts, 2 briefs, 3 new documents, 4 backlog, 5 background batches.
INTERACTIVE = 1
llm_priority: ContextVar[int] = ContextVar("llm_priority", default=INTERACTIVE)


@dataclass(frozen=True)
class ModelState:
    provider: str
    model: str
    available: bool = True
    limit_requests: int | None = None
    remaining_requests: int | None = None
    reset_requests_at: datetime | None = None
    limit_tokens: int | None = None
    remaining_tokens: int | None = None
    reset_tokens_at: datetime | None = None
    paused_until: datetime | None = None
    last_error: str | None = None
    observed_at: datetime | None = None

    def requests_left(self, now: datetime) -> int | None:
        """Requests available now, with what was earned back since the last response."""
        if self.remaining_requests is None or not self.limit_requests:
            return self.remaining_requests
        elapsed = (now - (self.observed_at or now)).total_seconds()
        earned = int(max(0.0, elapsed) * self.limit_requests / DAY_S)
        return min(self.limit_requests, self.remaining_requests + earned)


class StateStore(Protocol):
    def load(self) -> list[ModelState]: ...
    def save(self, state: ModelState) -> None: ...


class MemoryStateStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], ModelState] = {}

    def load(self) -> list[ModelState]:
        return list(self.rows.values())

    def save(self, state: ModelState) -> None:
        self.rows[(state.provider, state.model)] = state


class SqlStateStore:
    """Short transactions of its own; a failure never breaks a model call."""

    def load(self) -> list[ModelState]:
        from sqlalchemy import select

        from synoesis.core.db import session_scope
        from synoesis.core.models import LLMModelState

        fields = ModelState.__dataclass_fields__
        try:
            with session_scope() as session:
                rows = session.scalars(select(LLMModelState)).all()
                return [ModelState(**{f: getattr(r, f) for f in fields}) for r in rows]
        except Exception as exc:
            log.warning("quota state not loaded: %s", type(exc).__name__)
            return []

    def save(self, state: ModelState) -> None:
        from synoesis.core.db import session_scope
        from synoesis.core.models import LLMModelState

        try:
            with session_scope() as session:
                session.merge(LLMModelState(**state.__dict__))
        except Exception as exc:
            log.warning("quota state not saved: %s", type(exc).__name__)


def _number(value: str | None) -> int | None:
    try:
        return int(float(value)) if value else None
    except ValueError:
        return None


class QuotaBook:
    """What each model can still take, and who may use the last requests of the day."""

    REFRESH_S = 30.0

    def __init__(
        self,
        provider: str,
        store: StateStore | None = None,
        reserves: Mapping[int, float] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.provider = provider
        self.store = store or MemoryStateStore()
        self.reserves = dict(reserves or {})
        self.now = now
        self._lock = threading.Lock()
        self._states: dict[str, ModelState] = {}
        self._loaded_at = -1e9

    def _sync(self) -> None:
        """Pick up what the other process saw more recently."""
        if time.monotonic() - self._loaded_at < self.REFRESH_S:
            return
        self._loaded_at = time.monotonic()
        for state in self.store.load():
            if state.provider != self.provider:
                continue
            mine = self._states.get(state.model)
            if mine is None or (
                state.observed_at and state.observed_at > (mine.observed_at or state.observed_at)
            ):
                self._states[state.model] = state

    def state(self, model: str) -> ModelState:
        with self._lock:
            self._sync()
            return self._states.get(model) or ModelState(self.provider, model)

    def _put(self, state: ModelState) -> None:
        with self._lock:
            self._states[state.model] = state
        self.store.save(state)

    def observe(self, model: str, headers: Mapping[str, str]) -> None:
        if "x-ratelimit-remaining-requests" not in headers:
            return
        now = self.now()

        def at(name: str) -> datetime:
            return now + timedelta(seconds=parse_duration(headers.get(name)))

        self._put(
            replace(
                self.state(model),
                available=True,
                limit_requests=_number(headers.get("x-ratelimit-limit-requests")),
                remaining_requests=_number(headers.get("x-ratelimit-remaining-requests")),
                reset_requests_at=at("x-ratelimit-reset-requests"),
                limit_tokens=_number(headers.get("x-ratelimit-limit-tokens")),
                remaining_tokens=_number(headers.get("x-ratelimit-remaining-tokens")),
                reset_tokens_at=at("x-ratelimit-reset-tokens"),
                observed_at=now,
            )
        )

    def pause(self, model: str, seconds: float, reason: str) -> datetime:
        until = self.now() + timedelta(seconds=max(1.0, seconds))
        self._put(
            replace(
                self.state(model),
                paused_until=until,
                last_error=reason[:300],
                observed_at=self.now(),
            )
        )
        log.info("%s paused until %s (%s)", model, until.isoformat(timespec="seconds"), reason)
        return until

    def set_available(self, names: set[str], models: set[str]) -> None:
        """Record which configured models the provider really serves."""
        for model in models:
            state = self.state(model)
            if state.available != (model in names) or state.observed_at is None:
                self._put(
                    replace(
                        state, available=model in names, observed_at=state.observed_at or self.now()
                    )
                )

    def ready_at(self, model: str, priority: int | None = None) -> datetime | None:
        """None when a call may leave now, else the time at which to try again. Background
        work leaves a share of the day's requests to the analyst."""
        priority = llm_priority.get() if priority is None else priority
        state, now = self.state(model), self.now()
        if not state.available:
            return now + timedelta(hours=6)
        if state.paused_until and state.paused_until > now:
            return state.paused_until
        left = state.requests_left(now)
        if left is None or not state.limit_requests:
            return None
        floor = int(self.reserves.get(priority, 0.0) * state.limit_requests)
        if left > floor:
            return None
        per_request = DAY_S / state.limit_requests
        return now + timedelta(seconds=per_request * (floor - left + 1))


def snapshot(state: ModelState, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    return {**state.__dict__, "requests_left": state.requests_left(now)}
