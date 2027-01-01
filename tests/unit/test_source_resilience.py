"""Source resilience: degraded after 3 failures with an automatic fallback, recovery, and
GDELT pacing (interval + Retry-After)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
from helpers import FakeWeb, fixture_bytes, source

from synoesis.core.config import Settings
from synoesis.core.models import Source
from synoesis.core.storage import MemoryObjectStore
from synoesis.ingest.connectors.api.gdelt import GDELTConnector
from synoesis.ingest.connectors.base import IngestContext, build_context
from synoesis.ingest.core.models import SourceStatus
from synoesis.ingest.core.runner import (
    _record_failure,
    _update_status,
    fallback_config,
    fetch_with_fallback,
)

FEED = "https://www.japantimes.co.jp/feed"
GNEWS = "https://news.google.com/rss/search"
GDELT = "https://api.gdeltproject.org/api/v2/doc/doc"


class FakeSession:
    def __init__(self, row: Source) -> None:
        self.row, self.added = row, []  # type: ignore[var-annotated]

    def get(self, model: type, key: str) -> Source:
        return self.row

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def rollback(self) -> None: ...

    def commit(self) -> None: ...


def test_three_failures_degrade_the_source_and_switch_to_fallback(
    web: FakeWeb, make_ctx: Callable[[], tuple[IngestContext, list[Any]]]
) -> None:
    web.add(FEED, b"Forbidden", status=403)
    web.add(GNEWS, fixture_bytes("google_news.xml"))
    cfg = source(id="japan-times", url=FEED, language="en", country="JP")
    assert fallback_config(cfg) is None, "no detour unless the registry says so"
    news = {"kind": "google_news", "query": "site:japantimes.co.jp", "hl": "en-US", "gl": "JP"}
    cfg = cfg.model_copy(update={"fallback": {**news, "ceid": "JP:en", "url": None}})
    fallback = fallback_config(cfg)
    assert fallback is not None and fallback.query == "site:japantimes.co.jp"

    row = Source(id=cfg.id, status=SourceStatus.probation, fetch_state={})
    session = FakeSession(row)
    for attempt in (1, 2):
        ctx, _ = make_ctx()
        try:
            fetch_with_fallback(cfg, ctx, dict(row.fetch_state), None, degrade_after=3)
        except httpx.HTTPStatusError as exc:
            _record_failure(session, cfg.id, exc, 3, datetime.now(UTC))  # type: ignore[arg-type]
        assert row.status == SourceStatus.probation and row.fetch_state["failures"] == attempt

    ctx, _ = make_ctx()
    items, state, error = fetch_with_fallback(
        cfg, ctx, dict(row.fetch_state), None, degrade_after=3
    )
    assert items and error and "403" in error and state["fallback_active"]
    row.fetch_state = state
    _update_status(session, row, degraded=True)  # type: ignore[arg-type]
    assert row.status == SourceStatus.degraded

    # While the fallback is active the primary is not hammered.
    web.requests.clear()
    ctx, _ = make_ctx()
    fetch_with_fallback(cfg, ctx, dict(row.fetch_state), None, degrade_after=3)
    assert all(r.url.host == "news.google.com" for r in web.requests)

    # Primary back (after its retry date): previous status restored.
    web.add(FEED, fixture_bytes("rss_feed.xml"))
    ctx, _ = make_ctx()
    expired = {**row.fetch_state, "primary_retry_at": "2000-01-01T00:00:00+00:00"}
    _, state, error = fetch_with_fallback(cfg, ctx, expired, None, degrade_after=3)
    row.fetch_state = state
    _update_status(session, row, degraded=error is not None)  # type: ignore[arg-type]
    assert error is None and row.status == SourceStatus.probation


def test_gdelt_respects_interval_and_retry_after(settings: Settings, web: FakeWeb) -> None:
    calls = {"n": 0}

    def gdelt(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "7"})
        return httpx.Response(
            200,
            content=fixture_bytes("gdelt_artlist.json"),
            headers={"content-type": "application/json"},
        )

    web.routes[GDELT] = gdelt
    slept: list[float] = []
    ctx = build_context(
        settings.model_copy(update={"gdelt_min_interval_s": 6.0}),
        MemoryObjectStore(),
        transport=httpx.MockTransport(web.handler),
        sleep=slept.append,
    )
    cfg = source(kind="gdelt", url=None, query="(Algeria OR Mali)", language="en")
    connector = GDELTConnector(cfg, ctx)
    assert list(connector.fetch(None))
    assert 7.0 in slept  # Retry-After honoured
    assert any(5.9 <= s <= 6.0 for s in slept)  # >= 6 s between two GDELT requests
    assert ctx.limiter.overrides["api.gdeltproject.org"] == 6.0
