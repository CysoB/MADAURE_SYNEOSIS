"""Limits of the API: requests a minute, size of a request. One analyst never meets them; a
page that loops, or a script gone wrong, does."""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict, deque

from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Costly routes: a language model or a long computation behind each call.
COSTLY = ("/ask", "/investigations", "/ingest/run", "/documents/manual", "/exports/", "/sources")
FREE = ("/health", "/metrics")
WINDOW_S = 60.0
MAX_CLIENTS = 1000


class Window:
    """Sliding window, in memory: the API is one process on one machine."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._seen: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def wait_s(self, client: str, now: float | None = None) -> float:
        """0 when the call may go on, else the seconds to wait."""
        now = time.monotonic() if now is None else now
        with self._lock:
            seen = self._seen.setdefault(client, deque())
            self._seen.move_to_end(client)
            while seen and seen[0] <= now - WINDOW_S:
                seen.popleft()
            if len(seen) >= self.limit:
                return max(1.0, seen[0] + WINDOW_S - now)
            seen.append(now)
            while len(self._seen) > MAX_CLIENTS:
                self._seen.popitem(last=False)
            return 0.0


class LimitsMiddleware:
    def __init__(self, app: ASGIApp, per_minute: int, costly_per_minute: int, max_body: int):
        self.app, self.max_body = app, max_body
        self.all, self.costly = Window(per_minute), Window(costly_per_minute)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith(FREE):
            return await self.app(scope, receive, send)
        client = (scope.get("client") or ("local", 0))[0]
        costly = scope["path"].startswith("/exports/") or (
            scope["method"] == "POST" and scope["path"].startswith(COSTLY)
        )
        wait = self.all.wait_s(client) or (self.costly.wait_s(client) if costly else 0.0)
        if wait:
            return await _refuse(send, 429, "trop de requêtes, réessayer plus tard", int(wait) + 1)
        length = dict(scope["headers"]).get(b"content-length", b"0")
        if not length.isdigit() or int(length) > self.max_body:
            return await _refuse(send, 413, "requête trop volumineuse")
        return await self.app(scope, self._counted(receive), send)

    def _counted(self, receive: Receive) -> Receive:
        """A body sent without its length is cut at the same limit."""
        total = 0

        async def inner() -> Message:
            nonlocal total
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > self.max_body:
                    return {"type": "http.disconnect"}
            return message

        return inner


async def _refuse(send: Send, status: int, detail: str, retry_s: int = 0) -> None:
    headers = [(b"content-type", b"application/json")]
    if retry_s:
        headers.append((b"retry-after", str(retry_s).encode()))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": json.dumps({"detail": detail}).encode()})
