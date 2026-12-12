"""GDELT DOC 2.0 API (ArtList). GDELT asks for >= 5 s between requests and answers 429
otherwise: one combined OR query per run, a global minimum interval
(GDELT_MIN_INTERVAL_SECONDS), exponential backoff honouring Retry-After, and a cool-down
persisted in the source state so the next run (any process) waits too."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from synoesis.core.geo import country_from_name
from synoesis.ingest.connectors.api.common import fetch_json
from synoesis.ingest.connectors.base import Connector, IngestContext, require
from synoesis.ingest.core.models import RawItem, SourceConfig
from synoesis.processing.normalize import parse_datetime

ENDPOINT = "https://api.gdeltproject.org/api/v2/doc/doc"
HOST = "api.gdeltproject.org"
COOLDOWN = timedelta(minutes=15)
_LANGUAGES = {
    "english": "en",
    "french": "fr",
    "arabic": "ar",
    "japanese": "ja",
    "spanish": "es",
    "german": "de",
    "russian": "ru",
    "chinese": "zh",
    "portuguese": "pt",
    "italian": "it",
}


class GDELTConnector(Connector):
    kind = "gdelt"
    channel = "api"

    def __init__(
        self, cfg: SourceConfig, ctx: IngestContext, state: dict[str, Any] | None = None
    ) -> None:
        super().__init__(cfg, ctx, state)
        self.interval_s = max(5.0, ctx.settings.gdelt_min_interval_s)
        ctx.limiter.set_interval(HOST, self.interval_s)

    @classmethod
    def validate_config(cls, cfg: SourceConfig) -> None:
        require(cfg, "query")

    def url(self) -> str:
        query = {
            "query": self.cfg.query,
            "mode": "ArtList",
            "format": "json",
            "maxrecords": min(self.cfg.max_items, 250),
            "timespan": self.cfg.params.get("timespan", "1d"),
            "sort": "DateDesc",
        }
        return f"{ENDPOINT}?{urlencode(query)}"

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        now = self.ctx.now()
        until = self.state.get("cooldown_until")
        if until and now.isoformat() < until:
            raise RuntimeError(f"GDELT cool-down after 429 until {until}")
        try:
            data, raw_ref, sha = fetch_json(self, self.url(), backoff_s=self.interval_s)
        except Exception as exc:
            if getattr(getattr(exc, "response", None), "status_code", None) == 429:
                self.state["cooldown_until"] = (now + COOLDOWN).astimezone(UTC).isoformat()
            raise
        self.state.pop("cooldown_until", None)
        for article in (data or {}).get("articles", []):
            published = parse_datetime(article.get("seendate"))
            if since and published and published < since:
                continue
            language = _LANGUAGES.get(str(article.get("language", "")).lower())
            yield self.item(
                url=article["url"],
                title=article.get("title") or article["url"],
                published_at=published,
                language=language or self.cfg.language,
                raw_ref=raw_ref,
                sha256=sha,
                metadata={
                    "domain": article.get("domain"),
                    "publisher_country": country_from_name(article.get("sourcecountry")),
                    "via": "gdelt",
                },
            )
