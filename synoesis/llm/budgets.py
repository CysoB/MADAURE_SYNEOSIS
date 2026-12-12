"""Per-request budgets (tokens, calls, duration) and per-provider circuit breakers."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Budget:
    max_tokens: int
    max_calls: int
    max_seconds: float
    clock: Callable[[], float] = time.monotonic
    tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    started: float = field(default=-1.0)

    def __post_init__(self) -> None:
        self.started = self.clock()

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.max_seconds - (self.clock() - self.started))

    def check(self) -> None:
        if self.calls >= self.max_calls:
            raise BudgetExceeded(f"call budget exhausted ({self.max_calls})")
        if self.tokens >= self.max_tokens:
            raise BudgetExceeded(f"token budget exhausted ({self.max_tokens})")
        if self.remaining_seconds <= 0:
            raise BudgetExceeded(f"time budget exhausted ({self.max_seconds}s)")

    def record(self, input_tokens: int, output_tokens: int) -> None:
        self.calls += 1
        self.tokens += input_tokens + output_tokens
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens


class CircuitBreaker:
    """Opens after `failures` consecutive errors; half-opens after `reset_s`."""

    def __init__(
        self, failures: int, reset_s: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.threshold = failures
        self.reset_s = reset_s
        self._clock = clock
        self._failures = 0
        self._opened_at: float | None = None
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        with self._lock:
            if self._opened_at is None:
                return False
            if self._clock() - self._opened_at >= self.reset_s:
                self._opened_at = None  # half-open: let one call through
                self._failures = self.threshold - 1
                return False
            return True

    def success(self) -> None:
        with self._lock:
            self._failures, self._opened_at = 0, None

    def failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self.threshold:
                self._opened_at = self._clock()
