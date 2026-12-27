"""Vital checks of the collection framework: sheet gate, quota, conditional requests, 5xx,
provenance and the parsers of the new connectors."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from helpers import FakeWeb, source

from synoesis.core.config import PACKAGE_DIR, Settings
from synoesis.core.storage import MemoryObjectStore
from synoesis.ingest.connectors.base import IngestContext, RobotsDisallowed, build_context
from synoesis.ingest.connectors.signals import FrameworkClient
from synoesis.ingest.core.models import SourceConfig
from synoesis.ingest.core.quota import MemoryUsageStore, QuotaExceeded, QuotaLimiter
from synoesis.ingest.core.registry import build_connector, load_registry
from synoesis.ingest.core.runner import IncompleteSheetError, run_source
from synoesis.ingest.core.sheet import blocked_reason, complete, missing
from synoesis.signals.opensky import credit_cost

NOW = datetime(2026, 12, 24, 9, tzinfo=UTC)


def settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, env="test", llm_provider="fake", **overrides)  # type: ignore[call-arg]


def context(web: FakeWeb, quota: QuotaLimiter | None = None, **overrides: Any) -> IngestContext:
    ctx = build_context(
        settings(domain_min_interval_s=0, **overrides),
        MemoryObjectStore(),
        transport=httpx.MockTransport(web.handler),
        sleep=lambda s: None,
        quota=quota,
    )
    ctx.now = lambda: NOW
    return ctx


def test_every_enabled_source_has_a_complete_sheet() -> None:
    registry = load_registry(PACKAGE_DIR / "ingest" / "sources")
    assert {c.id: missing(c) for c in registry if c.enabled and missing(c)} == {}


def test_incomplete_sheet_never_runs() -> None:
    cfg = source()  # no licence
    assert missing(complete(cfg)) == ["license"]
    with pytest.raises(IncompleteSheetError, match="license"):
        run_source(cfg, None)  # type: ignore[arg-type]


def test_missing_secret_disables_the_source_and_is_named_not_shown() -> None:
    cfg = complete(source(kind="reliefweb", url=None, license="CC0"))
    assert blocked_reason(cfg, settings()) == "disabled_missing_credentials"
    assert blocked_reason(cfg, settings(reliefweb_appname="approved")) is None
    assert cfg.secret_ref == "RELIEFWEB_APPNAME"


def test_quota_stops_before_the_request_that_would_exceed_it() -> None:
    web = FakeWeb()
    web.add("https://api.example.org/x", "{}")
    limiter = QuotaLimiter("s", 3, "day", MemoryUsageStore(), safety=1.0, now=lambda: NOW)
    ctx = context(web, limiter)
    for _ in range(3):
        ctx.get("https://api.example.org/x")
    with pytest.raises(QuotaExceeded):
        ctx.get("https://api.example.org/x")
    assert len(web.requests) == 3


def test_server_errors_are_retried_and_count_in_the_quota() -> None:
    answers = iter([httpx.Response(502), httpx.Response(200, text="ok")])
    web = FakeWeb()
    web.routes["https://api.example.org/x"] = lambda request: next(answers)
    store = MemoryUsageStore()
    ctx = context(web, QuotaLimiter("s", 10, "day", store, now=lambda: NOW))
    assert ctx.get("https://api.example.org/x").text == "ok"
    assert list(store.used.values()) == [2]


def test_robots_and_conditional_requests_on_feeds() -> None:
    feed = "https://presse.example.org/rss"
    web = FakeWeb()
    web.add("https://presse.example.org/robots.txt", "User-agent: *\nDisallow: /rss")
    with pytest.raises(RobotsDisallowed):
        list(build_connector(source(), context(web)).fetch(None))
    web.add("https://presse.example.org/robots.txt", "User-agent: *\nDisallow: /admin")
    web.routes[feed] = lambda r: httpx.Response(
        304 if r.headers.get("if-none-match") else 200,
        headers={"etag": "v1"},
        text="<rss><channel><item><title>Titre</title>"
        "<link>https://presse.example.org/a</link></item></channel></rss>",
    )
    first = build_connector(source(), context(web))
    (item,) = first.fetch(None)
    assert item.robots_allowed is True and item.connector_version == "rss/1.0"
    assert item.sha256 in item.raw_ref  # the untouched answer is kept
    assert list(build_connector(source(), context(web), first.state).fetch(None)) == []


def _source(kind: str, **kw: Any) -> SourceConfig:
    return complete(source(id=kind, kind=kind, url=None, language="en", license="x", **kw))


def test_usgs_items_carry_position_and_event_time() -> None:
    web = FakeWeb()
    feature = {
        "id": "us1",
        "properties": {
            "mag": 5.1,
            "place": "10 km N of Chlef, Algeria",
            "time": 1798064451743,
            "updated": 1798065445040,
            "url": "https://earthquake.usgs.gov/e/us1",
        },
        "geometry": {"type": "Point", "coordinates": [1.3, 36.2, 10]},
    }
    web.add(
        "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_week.geojson",
        json.dumps({"features": [feature]}),
        headers={"content-type": "application/json"},
    )
    (item,) = build_connector(_source("usgs"), context(web)).fetch(None)
    assert item.country == "DZ" and item.metadata["lat"] == 36.2
    assert item.event_time and item.event_time < item.published_at  # type: ignore[operator]


def test_firms_never_leaks_its_key_in_an_error() -> None:
    web = FakeWeb()  # 404 everywhere
    connector = build_connector(_source("firms"), context(web, firms_map_key="secret-map-key"))
    with pytest.raises(RuntimeError) as failure:
        list(connector.fetch(None))
    assert "secret-map-key" not in str(failure.value)


def test_ucdp_takes_the_latest_release_once() -> None:
    header = (
        "id,type_of_violence,dyad_name,side_a,side_b,where_coordinates,country,"
        "date_start,best,latitude,longitude"
    )
    row = (
        "7,1,Government - JNIM,Government of Mali,JNIM,Gao,Mali,"
        "2026-11-03 00:00:00.000,4,16.2,-0.04"
    )
    web = FakeWeb()
    web.add("https://ucdp.uu.se/downloads/candidateged/GEDEvent_v26_0_10.csv", f"{header}\n{row}\n")
    connector = build_connector(_source("ucdp", params={"countries": ["ML"]}), context(web))
    (item,) = connector.fetch(None)
    assert item.country == "ML" and "4 death(s)" in (item.summary or "")
    assert connector.state["release"] == "26.0.10"
    assert list(build_connector(_source("ucdp"), context(web), connector.state).fetch(None)) == []


def test_opensky_calls_are_counted_in_credits() -> None:
    box = {"lamin": 0, "lamax": 15, "lomin": 0, "lomax": 20}
    assert credit_cost(box) == 3 and credit_cost({**box, "lamax": 1}) == 1
    web = FakeWeb()
    web.add("https://opensky.example/states", "{}")
    store = MemoryUsageStore()
    ctx = context(web, QuotaLimiter("signal-opensky", 4000, "day", store, now=lambda: NOW))
    FrameworkClient(ctx, "signal-opensky", cost=credit_cost).get(
        "https://opensky.example/states", params=box
    )
    assert list(store.used.values()) == [3]
