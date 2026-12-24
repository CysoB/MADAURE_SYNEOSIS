"""Client-side pacing from the rate-limit headers Groq returns on every response.

Groq sends `x-ratelimit-remaining-{requests,tokens}` and `x-ratelimit-reset-{requests,tokens}`
(durations such as "7.66s", "2m59.56s", "120ms"). Before each call we wait until the window
resets if what remains cannot cover the call; 429s are still retried by the SDK, which honours
`Retry-After`.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Mapping

import httpx

_DURATION = re.compile(
    r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m(?!s))?(?:(\d+(?:\.\d+)?)s)?(?:(\d+(?:\.\d+)?)ms)?"
)


def parse_duration(value: str | None) -> float:
    """Seconds in a Groq reset header ("1m30.5s", "450ms", "7s"); 0 when absent/unknown."""
    if not value:
        return 0.0
    value = value.strip()
    try:
        return float(value)  # Retry-After style: plain seconds
    except ValueError:
        pass
    match = _DURATION.fullmatch(value)
    if not match:
        return 0.0
    h, m, s, ms = (float(g) if g else 0.0 for g in match.groups())
    return h * 3600 + m * 60 + s + ms / 1000


class RateLimitPacer:
    """Thread-safe window state per model, fed by response headers."""

    def __init__(
        self,
        min_tokens: int = 3000,
        max_wait_s: float = 90.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        on_headers: Callable[[str, Mapping[str, str]], None] | None = None,
    ) -> None:
        self.on_headers = on_headers
        self.min_tokens = min_tokens
        self.max_wait_s = max_wait_s
        self.clock = clock
        self.sleep = sleep
        self._lock = threading.Lock()
        self._state: dict[str, tuple[float, float, float, float]] = {}
        self.waited_s = 0.0

    def observe(self, model: str, headers: Mapping[str, str]) -> None:
        if self.on_headers:
            self.on_headers(model, headers)
        if "x-ratelimit-remaining-tokens" not in headers:
            return
        now = self.clock()
        state = (
            float(headers.get("x-ratelimit-remaining-requests", "inf")),
            now + parse_duration(headers.get("x-ratelimit-reset-requests")),
            float(headers.get("x-ratelimit-remaining-tokens", "inf")),
            now + parse_duration(headers.get("x-ratelimit-reset-tokens")),
        )
        with self._lock:
            self._state[model] = state

    def delay(self, model: str, needed_tokens: int | None = None) -> float:
        with self._lock:
            state = self._state.get(model)
        if state is None:
            return 0.0
        requests, requests_reset, tokens, tokens_reset = state
        now = self.clock()
        wait = 0.0
        if requests < 1:
            wait = max(wait, requests_reset - now)
        if tokens < (needed_tokens or self.min_tokens):
            wait = max(wait, tokens_reset - now)
        return min(max(wait, 0.0), self.max_wait_s)

    def wait(self, model: str, needed_tokens: int | None = None) -> float:
        seconds = self.delay(model, needed_tokens)
        if seconds > 0:
            self.sleep(seconds)
            self.waited_s += seconds
        return seconds

    def http_client(self, timeout: float = 60.0) -> httpx.Client:
        """httpx client whose responses feed this pacer (model read from the request body)."""

        def hook(response: httpx.Response) -> None:
            body = response.request.content or b""
            found = re.search(rb'"model"\s*:\s*"([^"]+)"', body)
            if found:
                self.observe(found.group(1).decode(), response.headers)

        return httpx.Client(timeout=timeout, event_hooks={"response": [hook]})
