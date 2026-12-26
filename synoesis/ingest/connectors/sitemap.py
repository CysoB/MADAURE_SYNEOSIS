"""News sitemap connector (Google News sitemap convention, sitemap indexes followed)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

from lxml import etree

from synoesis.ingest.connectors.base import Connector, require
from synoesis.ingest.connectors.listing import read_new
from synoesis.ingest.core.models import RawItem, SourceConfig
from synoesis.processing.normalize import parse_datetime

NS = {
    "sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
    "news": "http://www.google.com/schemas/sitemap-news/0.9",
}
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)


def _text(node: etree._Element, path: str) -> str | None:
    found = node.find(path, NS)
    return found.text.strip() if found is not None and found.text else None


class SitemapConnector(Connector):
    kind = "sitemap"
    channel = "sitemap"

    @classmethod
    def validate_config(cls, cfg: SourceConfig) -> None:
        require(cfg, "url")

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        pending = [str(self.cfg.url)]
        max_files = int(self.cfg.params.get("max_sitemaps", 3))
        emitted = 0
        while pending and max_files > 0 and emitted < self.cfg.max_items:
            url = pending.pop(0)
            max_files -= 1
            response = self.ctx.get(url, check_robots=True)
            response.raise_for_status()
            raw_ref, sha = self.ctx.store_raw(
                self.cfg.id, response.content, "application/xml", ".xml"
            )
            root = etree.fromstring(response.content, _PARSER)
            if root.tag == f"{{{NS['sm']}}}sitemapindex":
                pending.extend(
                    loc
                    for loc in (_text(s, "sm:loc") for s in root.findall("sm:sitemap", NS))
                    if loc
                )
                continue
            if self.cfg.params.get("read_pages"):  # no title in the map: each page is read once
                yield from read_new(self, self._newest(root))
                return
            for node in root.findall("sm:url", NS):
                item = self._to_item(node, raw_ref, sha)
                if item is None or (since and item.published_at and item.published_at < since):
                    continue
                yield item
                emitted += 1
                if emitted >= self.cfg.max_items:
                    break

    @staticmethod
    def _newest(root: etree._Element) -> list[str]:
        dated = [
            (_text(n, "sm:lastmod") or "", _text(n, "sm:loc") or "")
            for n in root.findall("sm:url", NS)
        ]
        return [loc for _, loc in sorted(dated, reverse=True) if loc]

    def _to_item(self, node: etree._Element, raw_ref: str, sha: str) -> RawItem | None:
        loc = _text(node, "sm:loc")
        if not loc:
            return None
        title = _text(node, "news:news/news:title")
        published = _text(node, "news:news/news:publication_date") or _text(node, "sm:lastmod")
        return self.item(
            url=loc,
            title=title or loc.rstrip("/").rsplit("/", 1)[-1].replace("-", " "),
            published_at=parse_datetime(published),
            language=_text(node, "news:news/news:publication/news:language") or self.cfg.language,
            raw_ref=raw_ref,
            sha256=sha,
            robots_allowed=self.ctx.robots.allowed(loc),
            metadata={"keywords": _text(node, "news:news/news:keywords")},
        )
