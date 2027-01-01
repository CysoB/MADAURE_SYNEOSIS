"""Connector contract and the shared ingestion context (HTTP, robots, quotas, bronze)."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, ClassVar

import httpx

from synoesis.core.config import Settings
from synoesis.core.netguard import public_transport
from synoesis.core.storage import ObjectStore
from synoesis.ingest.core.models import HealthStatus, QuarantinedItem, RawItem, SourceConfig
from synoesis.ingest.core.quota import QuotaLimiter, SqlUsageStore, UsageStore
from synoesis.ingest.core.ratelimit import DomainRateLimiter
from synoesis.ingest.core.robots import RobotsCache, RobotsDisallowed, RobotsUnreachable
from synoesis.ingest.core.storage import store_raw

__all__ = ["Connector", "IngestContext", "RobotsDisallowed", "RobotsUnreachable", "build_context"]
RETRY_STATUSES = (429, 500, 502, 503, 504)
RETRY_EXCEPTIONS = (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.ConnectError)
MAX_BACKOFF_S = 120.0


def retry_delay(response: httpx.Response | None, attempt: int, base_s: float) -> float:
    """`Retry-After` (seconds or HTTP date) when given, else exponential backoff."""
    header = response.headers.get("retry-after") if response is not None else None
    if header:
        try:
            return min(MAX_BACKOFF_S, max(0.0, float(header)))
        except ValueError:
            try:
                delta = parsedate_to_datetime(header) - datetime.now(UTC)
                return min(MAX_BACKOFF_S, max(0.0, delta.total_seconds()))
            except (TypeError, ValueError):
                pass
    return min(MAX_BACKOFF_S, base_s * 2**attempt)


@dataclass
class IngestContext:
    settings: Settings
    http: httpx.Client
    robots: RobotsCache
    limiter: DomainRateLimiter
    store: ObjectStore
    quarantine: Callable[[QuarantinedItem], None]
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    sleep: Callable[[float], None] = time.sleep
    quota: QuotaLimiter | None = None

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        check_robots: bool = False,
        follow_redirects: bool = True,
        retries: int | None = None,
        backoff_s: float = 2.0,
        cost: int = 1,
    ) -> httpx.Response:
        """Polite GET: robots, source quota, per-domain interval, exponential backoff on
        network errors, 429 and 5xx (honouring Retry-After). Never retries a refusal (403)."""
        if check_robots:
            self.robots.check(url)
        attempts = self.settings.http_retries if retries is None else retries
        for attempt in range(attempts + 1):
            if self.quota is not None:
                self.quota.take(cost)  # retries count too: the provider counts them
            self.limiter.wait(url)
            try:
                response = self.http.get(url, headers=headers, follow_redirects=follow_redirects)
            except RETRY_EXCEPTIONS:
                if attempt == attempts:
                    raise
                self.sleep(retry_delay(None, attempt, backoff_s))
                continue
            if response.status_code in RETRY_STATUSES and attempt < attempts:
                self.sleep(retry_delay(response, attempt, backoff_s))
                continue
            return response
        raise AssertionError("unreachable")

    def store_raw(
        self, source_id: str, data: bytes, content_type: str, ext: str = ""
    ) -> tuple[str, str]:
        return store_raw(self.store, source_id, data, content_type, ext, self.now())


def build_http_client(
    settings: Settings, transport: httpx.BaseTransport | None = None
) -> httpx.Client:
    contact = f" contact:{settings.contact}" if settings.contact else ""
    user_agent = settings.user_agent + contact
    return httpx.Client(
        headers={
            "User-Agent": user_agent,
            "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, "
            "text/html;q=0.8, application/json;q=0.8, */*;q=0.5",
            "Accept-Language": "fr,en;q=0.8,ja;q=0.6",
        },
        timeout=httpx.Timeout(settings.http_timeout_s, connect=settings.http_connect_timeout_s),
        # Addresses come from sites, feeds and redirects: only the public internet is reached.
        transport=transport or public_transport(),
    )


def build_context(
    settings: Settings,
    store: ObjectStore,
    quarantine: Callable[[QuarantinedItem], None] | None = None,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
    quota: QuotaLimiter | None = None,
) -> IngestContext:
    http = build_http_client(settings, transport)
    return IngestContext(
        settings=settings,
        http=http,
        robots=RobotsCache(http, settings.user_agent, settings.robots_cache_ttl_s),
        limiter=DomainRateLimiter(settings.domain_min_interval_s, sleep=sleep),
        store=store,
        quarantine=quarantine or (lambda item: None),
        sleep=sleep,
        quota=quota,
    )


def quota_for(
    cfg: SourceConfig, settings: Settings, store: UsageStore | None = None
) -> QuotaLimiter | None:
    """Limiter computed from the registry sheet of the source."""
    if cfg.quota_value is None or cfg.quota_period is None:
        return None
    return QuotaLimiter(
        cfg.id,
        cfg.quota_value,
        cfg.quota_period,
        store or SqlUsageStore(),
        settings.quota_safety_ratio,
    )


class Connector(ABC):
    kind: ClassVar[str]
    channel: ClassVar[str]
    # Bumped when the parsing changes: stored on every document (provenance).
    version: ClassVar[str] = "1.0"

    def __init__(
        self, cfg: SourceConfig, ctx: IngestContext, state: dict[str, Any] | None = None
    ) -> None:
        self.cfg = cfg
        self.ctx = ctx
        # Persisted between runs (ETag, Last-Modified, last IMAP UID...).
        self.state: dict[str, Any] = dict(state or {})

    @classmethod
    def validate_config(cls, cfg: SourceConfig) -> None:
        """Raise ValueError when channel parameters are missing."""

    @abstractmethod
    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        """Yield new items since `since`, without downstream processing."""

    def healthcheck(self) -> HealthStatus:
        started = time.monotonic()
        try:
            count = sum(1 for _ in zip(range(5), self.fetch(None), strict=False))
        except Exception as exc:
            return HealthStatus(
                source_id=self.cfg.id, ok=False, detail=f"{type(exc).__name__}: {exc}"
            )
        latency = int((time.monotonic() - started) * 1000)
        return HealthStatus(
            source_id=self.cfg.id, ok=True, detail=f"{count} item(s) sampled", latency_ms=latency
        )

    def item(self, **fields: Any) -> RawItem:
        fields.setdefault("language", self.cfg.language)
        fields.setdefault("content_policy", self.cfg.fulltext)
        fields.setdefault("collected_at", self.ctx.now())
        fields.setdefault("connector_version", f"{self.kind}/{self.version}")
        return RawItem(source_id=self.cfg.id, channel=self.channel, **fields)


def require(cfg: SourceConfig, *names: str) -> None:
    missing = [n for n in names if not getattr(cfg, n)]
    if missing:
        raise ValueError(f"source {cfg.id!r} ({cfg.kind}) is missing: {', '.join(missing)}")
