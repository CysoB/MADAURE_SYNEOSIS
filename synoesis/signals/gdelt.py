"""GDELT DOC 2.0 timelines: share of world coverage and mean tone per followed country."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from synoesis.core.db import session_scope
from synoesis.signals.store import add_signal, latest_ts

ENDPOINT = "https://api.gdeltproject.org/api/v2/doc/doc"
MODES = {"timelinevol": "news_volume", "timelinetone": "news_tone"}


def parse_timeline(payload: dict[str, Any]) -> list[tuple[datetime, float]]:
    out = []
    for series in payload.get("timeline") or []:
        for point in series.get("data") or []:
            if point.get("value") is None:
                continue
            when = datetime.strptime(point["date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            out.append((when, float(point["value"])))
    return out


def hourly(points: list[tuple[datetime, float]]) -> list[tuple[datetime, float]]:
    """Mean per full hour: the 15-minute series is too noisy and four times as long."""
    buckets: dict[datetime, list[float]] = {}
    for when, value in points:
        buckets.setdefault(when.replace(minute=0, second=0), []).append(value)
    return [(hour, sum(v) / len(v)) for hour, v in sorted(buckets.items())]


def collect_gdelt(client: Any, countries: dict[str, str]) -> dict[str, int]:
    """`countries` maps an ISO2 code to the query sent to GDELT."""
    stats = {"points": 0, "anomalies": 0}
    for code, query in countries.items():
        for mode, signal_type in MODES.items():
            response = client.get(
                ENDPOINT, params={"query": query, "mode": mode, "format": "json", "timespan": "2d"}
            )
            response.raise_for_status()
            points = hourly(parse_timeline(response.json()))[:-1]  # the last hour is incomplete
            with session_scope() as session:
                known = latest_ts(session, "gdelt", signal_type, code)
                for when, value in points:
                    if known is None or when > known:
                        add_signal(
                            session,
                            source="gdelt",
                            signal_type=signal_type,
                            zone=code,
                            ts=when,
                            value=value,
                        )
                        stats["points"] += 1
    return stats
