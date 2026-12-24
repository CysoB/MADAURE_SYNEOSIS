"""USGS earthquake summary feeds (GeoJSON, no key, US public domain)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

from synoesis.core.geo import detect_countries
from synoesis.ingest.connectors.api.common import fetch_json
from synoesis.ingest.connectors.base import Connector
from synoesis.ingest.core.models import RawItem

FEEDS = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary"


def _when(ms: object) -> datetime | None:
    return datetime.fromtimestamp(float(ms) / 1000, tz=UTC) if isinstance(ms, int | float) else None


class USGSConnector(Connector):
    kind = "usgs"
    channel = "api"

    def url(self) -> str:
        return f"{FEEDS}/{self.cfg.params.get('feed', '4.5_week')}.geojson"

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        data, raw_ref, sha = fetch_json(self, self.url())
        for feature in (data or {}).get("features", [])[: self.cfg.max_items]:
            props = feature.get("properties") or {}
            when = _when(props.get("time"))
            updated = _when(props.get("updated"))
            if since and updated and updated < since:
                continue
            place = str(props.get("place") or "unknown region")
            lon, lat, depth = (feature.get("geometry") or {}).get("coordinates") or [None] * 3
            countries = detect_countries(place)
            yield self.item(
                url=props.get("url")
                or f"https://earthquake.usgs.gov/earthquakes/eventpage/{feature['id']}",
                title=f"Earthquake M{props.get('mag')} - {place}",
                summary=(
                    f"Magnitude {props.get('mag')} {props.get('magType') or ''} earthquake, "
                    f"{place}, depth {depth} km, at {when}. Review status: {props.get('status')}."
                ),
                published_at=updated or when,
                event_time=when,
                country=countries[0] if countries else None,
                raw_ref=raw_ref,
                sha256=sha,
                metadata={
                    "usgs_id": feature.get("id"),
                    "mag": props.get("mag"),
                    "lat": lat,
                    "lon": lon,
                    "depth": depth,
                    "tsunami": props.get("tsunami"),
                    "attribution": "U.S. Geological Survey",
                },
            )
