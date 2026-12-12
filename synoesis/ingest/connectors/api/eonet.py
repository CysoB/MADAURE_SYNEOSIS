"""NASA EONET v3: open natural events (wildfires, storms, volcanoes, ice)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from urllib.parse import urlencode

from synoesis.core.geo import detect_countries
from synoesis.ingest.connectors.api.common import fetch_json
from synoesis.ingest.connectors.base import Connector
from synoesis.ingest.core.models import RawItem
from synoesis.processing.normalize import parse_datetime

ENDPOINT = "https://eonet.gsfc.nasa.gov/api/v3/events"


class EONETConnector(Connector):
    kind = "eonet"
    channel = "api"

    def url(self) -> str:
        query = {
            "status": "open",
            "days": self.cfg.params.get("days", 7),
            "limit": min(self.cfg.max_items, 200),
        }
        return f"{ENDPOINT}?{urlencode(query)}"

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        data, raw_ref, sha = fetch_json(self, self.url())
        for event in (data or {}).get("events", []):
            geometry = event.get("geometry") or []
            dates = sorted(d for d in (parse_datetime(g.get("date")) for g in geometry) if d)
            latest = dates[-1] if dates else None
            if since and latest and latest < since:
                continue
            categories = [c.get("title") for c in event.get("categories", []) if c.get("title")]
            sources = event.get("sources") or []
            countries = detect_countries(event.get("title", ""))
            yield self.item(
                url=(sources[0].get("url") if sources else None)
                or event.get("link")
                or f"{ENDPOINT}/{event.get('id')}",
                title=event.get("title", "EONET event"),
                summary=f"{', '.join(categories)} event tracked by NASA EONET "
                f"({len(geometry)} observation(s)). {event.get('description') or ''}".strip(),
                published_at=latest,
                event_time=dates[0] if dates else None,
                country=countries[0] if countries else None,
                raw_ref=raw_ref,
                sha256=sha,
                metadata={
                    "eonet_id": event.get("id"),
                    "categories": categories,
                    "last_geometry": geometry[-1] if geometry else None,
                },
            )
