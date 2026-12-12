"""EMSC SeismicPortal FDSN event service (GeoJSON). CC BY 4.0, attribution required."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from urllib.parse import urlencode

from synoesis.core.geo import detect_countries
from synoesis.ingest.connectors.api.common import fetch_json
from synoesis.ingest.connectors.base import Connector
from synoesis.ingest.core.models import RawItem
from synoesis.processing.normalize import parse_datetime

ENDPOINT = "https://www.seismicportal.eu/fdsnws/event/1/query"


class EMSCConnector(Connector):
    kind = "emsc"
    channel = "api"

    def url(self, since: datetime | None) -> str:
        start = since or (self.ctx.now() - timedelta(days=2))
        query = {
            "format": "json",
            "limit": min(self.cfg.max_items, 500),
            "minmag": self.cfg.params.get("minmag", 4.5),
            "orderby": "time",
            "start": start.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        return f"{ENDPOINT}?{urlencode(query)}"

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        data, raw_ref, sha = fetch_json(self, self.url(since))
        for feature in (data or {}).get("features", []):
            props = feature.get("properties", {})
            region = str(props.get("flynn_region", "unknown region"))
            when = parse_datetime(props.get("time"))
            countries = detect_countries(region)
            yield self.item(
                url=f"https://www.seismicportal.eu/eventdetails.html?unid={props.get('unid')}",
                title=f"Earthquake M{props.get('mag')} - {region.title()}",
                summary=(
                    f"Magnitude {props.get('mag')} {props.get('magtype', '')} earthquake, "
                    f"depth {props.get('depth')} km, region {region.title()}, at {when}."
                ),
                published_at=parse_datetime(props.get("lastupdate")) or when,
                event_time=when,
                country=countries[0] if countries else None,
                raw_ref=raw_ref,
                sha256=sha,
                metadata={
                    "unid": props.get("unid"),
                    "mag": props.get("mag"),
                    "lat": props.get("lat"),
                    "lon": props.get("lon"),
                    "depth": props.get("depth"),
                    "attribution": "EMSC (CC BY 4.0)",
                },
            )
