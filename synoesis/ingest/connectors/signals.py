"""Signal collectors in the common framework. They write time series instead of documents,
so `fetch` yields nothing and `collect` runs the existing collector through a client that
applies the source's quota, politeness, retries and raw storage."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import httpx

from synoesis.ingest.connectors.base import Connector, IngestContext
from synoesis.ingest.core.models import RawItem


class FrameworkClient:
    """The two methods of `httpx.Client` the collectors use, on top of an IngestContext."""

    def __init__(
        self,
        ctx: IngestContext,
        source_id: str,
        retries: int | None = None,
        cost: Callable[[dict[str, Any]], int] = lambda params: 1,
    ) -> None:
        self.ctx = ctx
        self.source_id = source_id
        self.retries = retries
        self.cost = cost

    def get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        full = f"{url}?{urlencode(params)}" if params else url
        response = self.ctx.get(
            full, headers=headers, retries=self.retries, cost=self.cost(params or {})
        )
        if response.is_success:
            content_type = response.headers.get("content-type", "application/json")
            self.ctx.store_raw(self.source_id, response.content, content_type, ".json")
        return response

    def post(self, url: str, data: dict[str, str]) -> httpx.Response:
        """OAuth2 token request: neither counted in the data quota nor stored."""
        return self.ctx.http.post(url, data=data)


class SignalConnector(Connector):
    channel = "signal"

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        return iter(())

    def client(self) -> FrameworkClient:
        return FrameworkClient(self.ctx, self.cfg.id)

    def collect(self) -> dict[str, int]:
        raise NotImplementedError


class OpenSkyConnector(SignalConnector):
    """OAuth2 client credentials; one call costs 1 to 4 credits, by area."""

    kind = "opensky"

    def client(self) -> FrameworkClient:
        from synoesis.signals.opensky import credit_cost

        # A 429 means the credits of the day are gone: retrying would be useless.
        return FrameworkClient(self.ctx, self.cfg.id, retries=0, cost=credit_cost)

    def collect(self) -> dict[str, int]:
        from synoesis.signals.runner import collect_opensky

        return collect_opensky(self.ctx.settings, self.client())


class AISStreamConnector(SignalConnector):
    """WebSocket opened by the worker only; the key never reaches the browser."""

    kind = "aisstream"

    def collect(self) -> dict[str, int]:
        from synoesis.signals.runner import collect_ais

        if self.ctx.quota is not None:
            self.ctx.quota.take()  # one connection
        return collect_ais(self.ctx.settings)


class IODAConnector(SignalConnector):
    kind = "ioda"

    def collect(self) -> dict[str, int]:
        from synoesis.signals.runner import collect_ioda

        return collect_ioda(self.ctx.settings, self.client())


class PortWatchConnector(SignalConnector):
    kind = "portwatch"

    def collect(self) -> dict[str, int]:
        from synoesis.signals.runner import collect_portwatch

        return collect_portwatch(self.ctx.settings, self.client())


class ViewsConnector(SignalConnector):
    """VIEWS reference forecasts, stored in `external_forecasts`, apart from ours."""

    kind = "views"

    def collect(self) -> dict[str, int]:
        from synoesis.forecast.external import collect_views

        return collect_views(self.ctx.settings, self.client())


class GDELTVolumeConnector(SignalConnector):
    """Volume and tone of world press coverage per country: a signal, never evidence."""

    kind = "gdelt_volume"

    def collect(self) -> dict[str, int]:
        from synoesis.signals.gdelt import collect_gdelt

        self.ctx.limiter.set_interval(
            "api.gdeltproject.org", max(5.0, self.ctx.settings.gdelt_min_interval_s)
        )
        return collect_gdelt(self.client(), self.cfg.params.get("countries", {}))
