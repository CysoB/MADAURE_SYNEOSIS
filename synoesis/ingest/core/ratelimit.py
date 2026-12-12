"""Per-domain politeness: a minimum interval between two requests to the same host."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit


class DomainRateLimiter:
    def __init__(
        self,
        default_interval_s: float,
        overrides: dict[str, float] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.default_interval_s = default_interval_s
        self.overrides = overrides or {}
        self._clock = clock
        self._sleep = sleep
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def set_interval(self, host: str, interval_s: float) -> None:
        self.overrides[host] = max(interval_s, self.overrides.get(host, 0.0))

    def wait(self, url: str) -> None:
        host = urlsplit(url).hostname or ""
        interval = self.overrides.get(host, self.default_interval_s)
        with self._lock:
            now = self._clock()
            due = self._last.get(host, -interval) + interval
            delay = max(0.0, due - now)
            self._last[host] = now + delay
        if delay:
            self._sleep(delay)
