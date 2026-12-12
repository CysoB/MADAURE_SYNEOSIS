"""Polite article scraping: robots.txt first, metadata by default, full text only when the
source policy is `fulltext: allowed`. No paywall, captcha or login circumvention: the
scraper sends no cookies and runs no JavaScript."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import datetime

from synoesis.ingest.connectors.base import Connector, IngestContext, RobotsDisallowed
from synoesis.ingest.core.models import RawItem, SourceConfig
from synoesis.ingest.extractors.article import extract_article

log = logging.getLogger(__name__)


def scrape_page(connector: Connector, url: str) -> RawItem | None:
    """Fetch one page and build a RawItem according to the source content policy.
    Returns None when robots.txt disallows the URL (the page is then never requested)."""
    ctx: IngestContext = connector.ctx
    cfg = connector.cfg
    try:
        response = ctx.get(url, check_robots=True)
    except RobotsDisallowed:
        log.info("robots.txt disallows %s: skipped", url)
        return None
    response.raise_for_status()
    raw_ref, sha = ctx.store_raw(cfg.id, response.content, "text/html", ".html")
    meta = extract_article(response.text, str(response.url), want_text=cfg.fulltext == "allowed")
    return connector.item(
        url=meta.canonical_url or str(response.url),
        title=meta.title or url,
        summary=meta.description if cfg.fulltext != "none" else None,
        text=meta.text if cfg.fulltext == "allowed" else None,
        published_at=meta.published_at,
        language=meta.language[:2].lower() if meta.language else cfg.language,
        raw_ref=raw_ref,
        sha256=sha,
        robots_allowed=True,
        metadata={
            "author": meta.author,
            "site_name": meta.site_name,
            "modified_at": meta.modified_at.isoformat() if meta.modified_at else None,
            "extracted_from": meta.sources,
        },
    )


class ScrapeConnector(Connector):
    kind = "scrape"
    channel = "scrape"

    @classmethod
    def validate_config(cls, cfg: SourceConfig) -> None:
        if not (cfg.urls or cfg.url):
            raise ValueError(f"source {cfg.id!r} (scrape) needs `url` or `urls`")

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        urls = [str(u) for u in self.cfg.urls] or [str(self.cfg.url)]
        for url in urls[: self.cfg.max_items]:
            item = scrape_page(self, url)
            if item is not None:
                yield item
