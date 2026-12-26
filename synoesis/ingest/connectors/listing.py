"""Public list page of a site without a feed: the links that look like articles, then each new
article once, through the same polite reading as the others (robots.txt, one request at a time
for a site, no cookie, no script)."""

from __future__ import annotations

import html
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit

import httpx

from synoesis.ingest.connectors.base import Connector, require
from synoesis.ingest.connectors.scrape import scrape_page
from synoesis.ingest.core.models import RawItem, SourceConfig

log = logging.getLogger(__name__)
_LINK = re.compile(r"<a\b[^>]*?\bhref\s*=\s*[\"']([^\"'#]+)", re.I)
REMEMBERED = 400


def article_links(page: str, base: str, pattern: str) -> list[str]:
    """Links of the same site that match `pattern`, in the order of the page."""
    wanted, host = re.compile(pattern), urlsplit(base).hostname
    found = (urljoin(base, html.unescape(link.strip())) for link in _LINK.findall(page))
    return list(
        dict.fromkeys(u for u in found if urlsplit(u).hostname == host and wanted.search(u))
    )


def day_in_address(url: str) -> datetime | None:
    """Day of an article whose page gives none, when its address holds it (/20261226/...)."""
    found = re.search(r"/(20\d\d)[-/]?(\d\d)[-/]?(\d\d)/", url)
    try:
        return datetime(*map(int, found.groups()), tzinfo=UTC) if found else None  # type: ignore[arg-type, misc]
    except ValueError:
        return None


class ListingConnector(Connector):
    kind = "listing"
    channel = "scrape"

    @classmethod
    def validate_config(cls, cfg: SourceConfig) -> None:
        require(cfg, "url")
        pattern = cfg.params.get("article")
        if not pattern:
            raise ValueError(f"source {cfg.id!r} (listing) needs `params.article`, a pattern")
        re.compile(str(pattern))

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        response = self.ctx.get(str(self.cfg.url), check_robots=True)
        response.raise_for_status()
        links = article_links(response.text, str(response.url), str(self.cfg.params["article"]))
        if not links:
            # A redesign must show as a failure, not as a day without news.
            raise ValueError("no article link on the list page")
        yield from read_new(self, links)


def read_new(connector: Connector, links: list[str]) -> Iterator[RawItem]:
    """Each article once: those already read are remembered between two runs."""
    seen: list[str] = list(connector.state.get("seen", []))
    known = set(seen)
    for url in [u for u in links if u not in known][: connector.cfg.max_items]:
        seen.append(url)
        connector.state["seen"] = seen[-REMEMBERED:]
        try:
            item = scrape_page(connector, url)
        except httpx.HTTPStatusError as exc:
            log.info("article skipped, HTTP %s", exc.response.status_code)
            continue
        if item is not None:
            yield (
                item
                if item.published_at
                else item.model_copy(update={"published_at": day_in_address(url)})
            )
