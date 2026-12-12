"""Manual upload: an analyst submits a URL; it is scraped with the same polite rules."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

from synoesis.ingest.connectors.base import Connector
from synoesis.ingest.connectors.scrape import scrape_page
from synoesis.ingest.core.models import RawItem


class ManualUploadConnector(Connector):
    kind = "manual"
    channel = "manual"

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        # URLs arrive on demand (API job queue), never on a schedule.
        for url in self.state.pop("pending_urls", []):
            item = scrape_page(self, url)
            if item is not None:
                yield item

    def submit(self, url: str) -> None:
        self.state.setdefault("pending_urls", []).append(url)
