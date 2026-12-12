"""Google News RSS search connector (`q`, `hl`, `gl`, `ceid`).

Google News links point to news.google.com. They are resolved to the publisher URL when
the article id embeds it (legacy format). Current ids are opaque and Google serves no HTTP
redirect (resolution would need an undocumented internal endpoint, which we do not call):
the Google link is then kept and the publisher name and site are recorded in metadata."""

from __future__ import annotations

import base64
import re
from typing import Any
from urllib.parse import quote_plus, urlsplit

from synoesis.ingest.connectors.base import require
from synoesis.ingest.connectors.rss import RSSConnector
from synoesis.ingest.core.models import RawItem, SourceConfig

_EMBEDDED_URL = re.compile(rb"https?://[\x21-\x7e]+")


def decode_google_news_url(url: str) -> str | None:
    parts = urlsplit(url)
    if parts.hostname != "news.google.com":
        return url
    match = re.search(r"/articles/([A-Za-z0-9_-]+)", parts.path)
    if not match:
        return None
    article_id = match.group(1)
    try:
        decoded = base64.urlsafe_b64decode(article_id + "=" * (-len(article_id) % 4))
    except (ValueError, TypeError):
        return None
    found = _EMBEDDED_URL.search(decoded)
    if not found:
        return None
    # The URL is length-prefixed protobuf: strip trailing protobuf bytes if any.
    candidate = found.group(0).decode("ascii", "ignore")
    return candidate if "news.google.com" not in candidate else None


class GoogleNewsConnector(RSSConnector):
    kind = "google_news"
    channel = "google_news"

    @classmethod
    def validate_config(cls, cfg: SourceConfig) -> None:
        require(cfg, "query", "hl", "gl", "ceid")

    def feed_url(self) -> str:
        return (
            f"https://news.google.com/rss/search?q={quote_plus(self.cfg.query or '')}"
            f"&hl={self.cfg.hl}&gl={self.cfg.gl}&ceid={quote_plus(self.cfg.ceid or '')}"
        )

    def entry_to_item(self, entry: Any, raw_ref: str, sha: str) -> RawItem | None:
        item = super().entry_to_item(entry, raw_ref, sha)
        if item is None:
            return None
        source = entry.get("source") or {}
        publisher = source.get("title")
        title = item.title
        if publisher and title.endswith(f" - {publisher}"):
            title = title[: -len(publisher) - 3].rstrip()
        resolved = decode_google_news_url(item.url)
        metadata = {
            **item.metadata,
            "google_url": item.url,
            "publisher": publisher,
            "publisher_url": source.get("href"),
            "url_resolved": resolved is not None,
        }
        # Google News summaries only repeat the headline as HTML links: drop them.
        return item.model_copy(
            update={
                "url": resolved or item.url,
                "title": title,
                "summary": None,
                "metadata": metadata,
            }
        )
