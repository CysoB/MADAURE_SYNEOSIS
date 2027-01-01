"""RSS/Atom connector with conditional requests (ETag / If-Modified-Since)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import Any

import feedparser

from synoesis.ingest.connectors.base import Connector, require
from synoesis.ingest.core.models import RawItem, SourceConfig
from synoesis.processing.normalize import html_to_text, parse_datetime


class RSSConnector(Connector):
    kind = "rss"
    channel = "rss"
    robots_allowed: bool | None = None

    @classmethod
    def validate_config(cls, cfg: SourceConfig) -> None:
        require(cfg, "url")

    def feed_url(self) -> str:
        return str(self.cfg.url)

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        headers: dict[str, str] = {}
        if etag := self.state.get("etag"):
            headers["If-None-Match"] = etag
        if modified := self.state.get("last_modified"):
            headers["If-Modified-Since"] = modified
        url = self.feed_url()
        allowed = self.ctx.robots.allowed(url)
        if not allowed and self.ctx.settings.robots_enforce_feeds:
            self.ctx.robots.check(url)
        self.robots_allowed = allowed
        response = self.ctx.get(url, headers=headers)
        if response.status_code == 304:
            return
        response.raise_for_status()
        raw_ref, sha = self.ctx.store_raw(
            self.cfg.id,
            response.content,
            response.headers.get("content-type", "application/xml"),
            ".xml",
        )
        parsed = feedparser.parse(response.content)
        if parsed.bozo and not parsed.entries:
            raise ValueError(f"unparseable feed: {parsed.get('bozo_exception')}")
        # The whole feed: the cap of one visit is applied later, to the articles not seen yet.
        for entry in parsed.entries:
            item = self.entry_to_item(entry, raw_ref, sha)
            if item is None:
                continue
            if since and item.published_at and item.published_at < since:
                continue
            yield item
        # Only remember validators once the whole feed has been consumed.
        self.state["etag"] = response.headers.get("etag", "")
        self.state["last_modified"] = response.headers.get("last-modified", "")

    def entry_to_item(self, entry: Any, raw_ref: str, sha: str) -> RawItem | None:
        link = entry.get("link")
        title = html_to_text(entry.get("title", ""))
        if not link or not title:
            return None
        text = None
        if self.cfg.fulltext == "allowed" and entry.get("content"):
            text = entry["content"][0].get("value")
        summary = entry.get("summary") if self.cfg.fulltext != "none" else None
        return self.item(
            url=link,
            title=title,
            summary=summary,
            text=text,
            published_at=parse_datetime(
                entry.get("published_parsed") or entry.get("updated_parsed")
            ),
            raw_ref=raw_ref,
            sha256=sha,
            robots_allowed=self.robots_allowed,
            metadata={
                "guid": entry.get("id"),
                "author": entry.get("author"),
                "tags": [t.get("term") for t in entry.get("tags", []) if t.get("term")],
            },
        )
