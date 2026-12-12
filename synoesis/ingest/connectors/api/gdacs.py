"""GDACS event list API (GeoJSON). Automatic alerts: always `reported_claim`, to confirm."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from urllib.parse import urlencode

from synoesis.core.geo import country_from_name
from synoesis.ingest.connectors.api.common import fetch_json
from synoesis.ingest.connectors.base import Connector
from synoesis.ingest.core.models import RawItem
from synoesis.processing.normalize import parse_datetime

ENDPOINT = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH"
_TYPES = {
    "EQ": "Earthquake",
    "TC": "Tropical cyclone",
    "FL": "Flood",
    "VO": "Volcano",
    "DR": "Drought",
    "WF": "Wildfire",
    "TS": "Tsunami",
}


class GDACSConnector(Connector):
    kind = "gdacs"
    channel = "api"

    def url(self) -> str:
        today = self.ctx.now().date()
        days = int(self.cfg.params.get("days", 7))
        query = {
            "eventlist": self.cfg.params.get("eventlist", "EQ;TC;FL;VO;DR;WF"),
            "alertlevel": self.cfg.params.get("alertlevel", "Orange;Red"),
            "fromDate": (today - timedelta(days=days)).isoformat(),
            "toDate": today.isoformat(),
        }
        return f"{ENDPOINT}?{urlencode(query)}"

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        data, raw_ref, sha = fetch_json(self, self.url())
        for feature in (data or {}).get("features", [])[: self.cfg.max_items]:
            props = feature.get("properties", {})
            event_type = _TYPES.get(props.get("eventtype", ""), props.get("eventtype", "Event"))
            alert = props.get("alertlevel", "")
            name = props.get("name") or props.get("description") or event_type
            severity = (props.get("severitydata") or {}).get("severitytext", "")
            report = (props.get("url") or {}).get("report")
            yield self.item(
                url=report
                or f"https://www.gdacs.org/report.aspx?eventid={props.get('eventid')}"
                f"&eventtype={props.get('eventtype')}",
                title=f"GDACS {alert} alert - {event_type}: {name}",
                summary=f"{event_type} ({alert} alert). {severity}. "
                f"Country: {props.get('country', '?')}. Automatic alert, to be confirmed.",
                published_at=parse_datetime(props.get("datemodified") or props.get("fromdate")),
                event_time=parse_datetime(props.get("fromdate")),
                country=country_from_name(props.get("country")),
                raw_ref=raw_ref,
                sha256=sha,
                metadata={
                    "eventid": props.get("eventid"),
                    "eventtype": props.get("eventtype"),
                    "alertlevel": alert,
                    "geometry": feature.get("geometry"),
                    "attribution": "Global Disaster Alert and Coordination System, GDACS",
                },
            )
