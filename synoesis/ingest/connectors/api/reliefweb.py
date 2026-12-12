"""ReliefWeb API v2 reports. A pre-approved `appname` is mandatory since 2025-11-01:
without RELIEFWEB_APPNAME the connector is disabled."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import datetime
from urllib.parse import urlencode

from synoesis.core.geo import country_from_name
from synoesis.ingest.connectors.api.common import fetch_json
from synoesis.ingest.connectors.base import Connector
from synoesis.ingest.core.models import HealthStatus, RawItem
from synoesis.processing.normalize import parse_datetime

ENDPOINT = "https://api.reliefweb.int/v2/reports"
log = logging.getLogger(__name__)


class ReliefWebConnector(Connector):
    kind = "reliefweb"
    channel = "api"

    @property
    def appname(self) -> str:
        return self.ctx.settings.reliefweb_appname

    def url(self) -> str:
        fields = ["title", "url", "date.created", "source.shortname", "primary_country.name"]
        if self.cfg.fulltext == "allowed":
            fields.append("body")
        params: list[tuple[str, str | int]] = [
            ("appname", self.appname),
            ("limit", min(self.cfg.max_items, 100)),
            ("sort[]", "date.created:desc"),
        ]
        params += [("fields[include][]", f) for f in fields]
        if self.cfg.query:
            params.append(("query[value]", self.cfg.query))
        return f"{ENDPOINT}?{urlencode(params)}"

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        if not self.appname:
            log.warning("RELIEFWEB_APPNAME not set: source %s disabled", self.cfg.id)
            return
        data, raw_ref, sha = fetch_json(self, self.url())
        for record in (data or {}).get("data", []):
            fields = record.get("fields", {})
            published = parse_datetime((fields.get("date") or {}).get("created"))
            if since and published and published < since:
                continue
            sources = [s.get("shortname") for s in fields.get("source", []) if s.get("shortname")]
            country = (fields.get("primary_country") or {}).get("name")
            yield self.item(
                url=fields.get("url") or f"https://reliefweb.int/node/{record.get('id')}",
                title=fields.get("title", "(untitled)"),
                summary=f"Report by {', '.join(sources)}" + (f" on {country}" if country else ""),
                text=fields.get("body") if self.cfg.fulltext == "allowed" else None,
                published_at=published,
                country=country_from_name(country),
                raw_ref=raw_ref,
                sha256=sha,
                metadata={"reliefweb_id": record.get("id"), "publishers": sources},
            )

    def healthcheck(self) -> HealthStatus:
        if not self.appname:
            return HealthStatus(
                source_id=self.cfg.id, ok=False, detail="RELIEFWEB_APPNAME not set (disabled)"
            )
        return super().healthcheck()
