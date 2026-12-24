"""ntfy delivery. The topic is a secret: it is never logged, never returned by the API."""

from __future__ import annotations

import logging
import unicodedata
from collections import deque
from datetime import UTC, datetime, timedelta

import httpx

from synoesis.core.config import Settings

log = logging.getLogger(__name__)

PRIORITY = {"critical": "urgent", "warning": "default", "info": "default"}


def header_value(value: str) -> str:
    """httpx encodes headers as ASCII: fold accents and drop the rest."""
    folded = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    return folded or "SYNOESIS"


class RateWindow:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.sent: deque[datetime] = deque()

    def allow(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(UTC)
        cutoff = now - timedelta(hours=1)
        while self.sent and self.sent[0] < cutoff:
            self.sent.popleft()
        if len(self.sent) >= self.limit:
            return False
        self.sent.append(now)
        return True


def send(
    settings: Settings,
    title: str,
    body: str,
    severity: str,
    click: str,
    client: httpx.Client | None = None,
    window: RateWindow | None = None,
) -> bool:
    topic = settings.ntfy_topic.get_secret_value()
    if not settings.ntfy_enabled or not topic:
        return False
    if window is not None and not window.allow():
        log.warning("ntfy hourly cap reached; notification skipped")
        return False
    headers = {
        "Title": header_value(title[:120]),
        "Priority": PRIORITY.get(severity, "default"),
        "Tags": "satellite",
        "Click": header_value(click),
    }
    own = client is None
    client = client or httpx.Client(timeout=15)
    httpx_log = logging.getLogger("httpx")
    previous_level = httpx_log.level
    httpx_log.setLevel(logging.WARNING)
    try:
        response = client.post(
            f"{settings.ntfy_base_url.rstrip('/')}/{topic}",
            content=body.encode("utf-8"),
            headers=headers,
        )
        ok = response.status_code == 200
        if not ok:
            log.warning("ntfy delivery failed: HTTP %s", response.status_code)
        return ok
    except Exception as exc:
        log.warning("ntfy delivery failed: %s", type(exc).__name__)
        return False
    finally:
        httpx_log.setLevel(previous_level)
        if own:
            client.close()
