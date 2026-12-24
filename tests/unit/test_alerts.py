"""Vital alert checks: matching, cooldown, anomaly rule, ntfy priority, topic never logged."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx

from synoesis.alerts.engine import anomaly_confirms_event, cooled_down, matches_watchlist
from synoesis.alerts.ntfy import RateWindow, header_value, send
from synoesis.core.config import Settings


def _watch(**kwargs: object) -> SimpleNamespace:
    base = dict(
        countries=["DZ", "MA"],
        bbox=[-17.2, 18.9, 12.0, 37.6],
        zones=[],
        categories=[],
        keywords=[],
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_watchlist_matches_country_and_bbox() -> None:
    watch = _watch()
    assert matches_watchlist(watch, country="DZ", category="protest", title="Alger")  # type: ignore[arg-type]
    assert not matches_watchlist(watch, country="JP", category="protest", title="Tokyo")  # type: ignore[arg-type]


def test_cooldown_blocks_duplicate_inside_window() -> None:
    now = datetime(2026, 12, 13, 12, tzinfo=UTC)
    assert cooled_down(None, 360, now)
    assert not cooled_down(now - timedelta(minutes=10), 360, now)
    assert cooled_down(now - timedelta(minutes=400), 360, now)


def test_signal_anomaly_never_confirms_an_event() -> None:
    assert anomaly_confirms_event(True) is False


def test_ntfy_uses_urgent_priority_and_never_logs_topic(caplog: object) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        ntfy_enabled=True,
        ntfy_topic="secret-topic-do-not-log",
        ntfy_base_url="https://ntfy.test",
        env="test",
        llm_provider="fake",
    )
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["priority"] = request.headers["Priority"]
        seen["title"] = request.headers["Title"]
        seen["click"] = request.headers["Click"]
        return httpx.Response(200, json={"id": "1"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with caplog.at_level(logging.DEBUG):  # type: ignore[attr-defined]
        ok = send(
            settings,
            "Alerte critique",
            "corps",
            "critical",
            "http://localhost:3000/alerts?alert=1",
            client=client,
            window=RateWindow(30),
        )
    assert ok
    assert seen["priority"] == "urgent"
    assert seen["title"] == "Alerte critique"
    assert "secret-topic-do-not-log" not in caplog.text  # type: ignore[attr-defined]
    client.close()


def test_ntfy_title_header_is_latin1() -> None:
    assert header_value("SYNOESIS — résumé") == "SYNOESIS  resume"


def test_ntfy_hourly_cap() -> None:
    window = RateWindow(2)
    now = datetime(2026, 12, 13, tzinfo=UTC)
    assert window.allow(now)
    assert window.allow(now)
    assert not window.allow(now)
