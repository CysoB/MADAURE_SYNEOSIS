"""Vital connector checks from fixtures: token refresh, 429, AIS subscribe/decimate, parsers."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
from helpers import fixture_bytes

from synoesis.core.config import Settings
from synoesis.signals.aisstream import AisBuffer
from synoesis.signals.flights import describe_flight, direction_label, notable_aircraft
from synoesis.signals.importance import aircraft_importance, ship_importance
from synoesis.signals.ioda import parse_series
from synoesis.signals.opensky import Aircraft, TokenCache, fetch_bbox, parse_states
from synoesis.signals.portwatch import PAGE, paginate, parse_daily
from synoesis.signals.store import drop_vs_baseline


def test_opensky_refreshes_token_and_honours_429() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        opensky_client_id="id",
        opensky_client_secret="secret",
        env="test",
        llm_provider="fake",
    )
    calls = {"token": 0, "states": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            calls["token"] += 1
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 1800})
        calls["states"] += 1
        if calls["states"] == 1:
            return httpx.Response(429, headers={"Retry-After": "12"})
        return httpx.Response(200, json=json.loads(fixture_bytes("opensky_states.json")))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cache = TokenCache()
    limited = fetch_bbox(settings, client, cache, [2.0, 36.0, 4.0, 37.5])
    assert limited.retry_after == 12
    assert calls["token"] == 1
    cache.expires_at = 0
    ok = fetch_bbox(settings, client, cache, [2.0, 36.0, 4.0, 37.5])
    assert calls["token"] == 2
    assert len(ok.aircraft) == 1
    plane = parse_states(json.loads(fixture_bytes("opensky_states.json")))[0]
    assert plane.callsign == "DAH123"
    assert plane.squawk == "1000"
    assert plane.altitude == 10000
    assert aircraft_importance({"squawk": "7700", "callsign": "ABC"}) == (
        "critical",
        "squawk 7700, urgence",
    )
    assert aircraft_importance({"callsign": ""})[0] == "attention"
    assert aircraft_importance({"callsign": "AFR123"})[0] == "routine"
    assert aircraft_importance({"heading": 12})[0] == "routine"
    assert ship_importance({"ship_type": 82})[0] == "attention"
    assert ship_importance({"ship_type": "70"})[0] == "routine"
    client.close()


def test_ais_subscription_is_immediate_and_positions_are_decimated() -> None:
    buffer = AisBuffer(max_size=10, decimate_s=300)
    payload = buffer.subscription("k", [[[12.0, 43.0], [13.5, 44.0]]])
    body = json.loads(payload)
    assert body["APIKey"] == "k" and body["BoundingBoxes"]
    raw = fixture_bytes("ais_position.json").decode()
    now = datetime(2026, 12, 13, tzinfo=UTC)
    first = buffer.accept(raw, now)
    second = buffer.accept(raw, now + timedelta(seconds=30))
    third = buffer.accept(raw, now + timedelta(seconds=301))
    assert first is not None and second is None and third is not None


def test_ioda_and_portwatch_parsers() -> None:
    series = parse_series(json.loads(fixture_bytes("ioda_bgp.json")))
    assert [v for _, v in series] == [1200, 1180, 400, 390]
    rows = parse_daily(
        json.loads(fixture_bytes("portwatch_page.json"))["features"]
        and [f["attributes"] for f in json.loads(fixture_bytes("portwatch_page.json"))["features"]]
    )
    assert rows[0][0] == "Suez Canal" and rows[0][2] == 42
    pages = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        pages["n"] += 1
        offset = int(request.url.params.get("resultOffset", "0"))
        if offset == 0:
            features = [{"attributes": {"portname": "Suez Canal", "date": 1, "n_total": 1}}] * PAGE
            return httpx.Response(200, json={"features": features, "exceededTransferLimit": True})
        return httpx.Response(
            200,
            json={
                "features": [{"attributes": {"portname": "Suez Canal", "date": 1, "n_total": 2}}],
                "exceededTransferLimit": False,
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fetched = paginate(client, "https://portwatch.test/query")
    assert pages["n"] == 2 and len(fetched) == PAGE + 1
    client.close()
    assert drop_vs_baseline(10, 30, 0.35) is not None
    assert drop_vs_baseline(28, 30, 0.35) is None


def test_flight_label_and_zone_cap() -> None:
    profile = describe_flight("AFR123", 45, "France", 10600)
    assert profile["flight_type"] == "commercial"
    assert "Air France" in profile["summary"]
    assert "nord-est" in profile["summary"]
    assert direction_label(180) == "le sud"
    assert describe_flight("")["flight_type"] == "unknown"
    planes = [Aircraft(f"{i:06x}", "N123AB", 0, 0, 90, False, altitude=1000) for i in range(40)]
    planes[0] = Aircraft("abc123", "AFR1", 1, 1, 90, False, altitude=11000)
    kept = notable_aircraft(planes, limit=30)
    assert len(kept) == 30
    assert kept[0].callsign == "AFR1"
