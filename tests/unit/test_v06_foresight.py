"""Signals are not facts, forecasts never see the future, the MCP server only reads."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import anyio
import httpx
import numpy as np
import pytest

from synoesis.analysis.narratives import WARNING as POSTS_WARNING
from synoesis.analysis.narratives import Post, cluster, near_identical
from synoesis.analysis.weak_signals import (
    WARNING,
    Doc,
    bursts,
    new_actors,
    new_pairs,
    precision_at,
    settled,
)
from synoesis.core.config import Settings
from synoesis.core.models import WeakSignal
from synoesis.mcp_server import NOTICE, RateLimit, Reader, build_server, require_token
from synoesis.signals import sentinel

NOW = datetime(2026, 12, 25, tzinfo=UTC)
SINCE = NOW - timedelta(days=7)
A, B = uuid.uuid4(), uuid.uuid4()
NAMES = {A: "Acteur A", B: "Acteur B"}


def doc(source: str, days_ago: float, actors=(), title="titre", country="ML", language="fr") -> Doc:
    return Doc(
        uuid.uuid4(), source, NOW - timedelta(days=days_ago), language, title, (country,), actors
    )


def test_new_actor_needs_history_volume_and_two_sources() -> None:
    past = [doc("s1", 20) for _ in range(25)]
    recent = [doc("s1", 1, (A,)), doc("s2", 1, (A,)), doc("s2", 2, (A,))]
    found = new_actors([*past, *recent], NAMES, SINCE)
    assert [f.key for f in found] == [f"new_actor:{A}:ML"]
    assert "jamais" in found[0].description
    assert not new_actors([*past, *recent[1:]], NAMES, SINCE)  # two documents only
    assert not new_actors([*past, doc("s1", 15, (A,)), *recent], NAMES, SINCE)  # already seen
    assert not new_actors([*past[:5], *recent], NAMES, SINCE)  # country hardly covered


def test_a_new_source_makes_nothing_new() -> None:
    kept = settled([doc("old", 20), doc("old", 1), doc("fresh", 1)], SINCE)
    assert {d.source for d in kept} == {"old"}


def test_new_pair_of_known_actors_only() -> None:
    past = [doc("s1", 20, (A,)) for _ in range(5)] + [doc("s1", 20, (B,)) for _ in range(5)]
    recent = [doc(f"s{i}", 1, (A, B)) for i in range(3)]
    assert len(new_pairs([*past, *recent], NAMES, SINCE)) == 1
    assert not new_pairs([*past[:5], *recent], NAMES, SINCE)


def test_burst_is_measured_against_the_past() -> None:
    past = [doc("s1", 5 + i % 10, title=f"budget numéro{i}") for i in range(200)]
    recent = [doc(f"s{i % 4}", 1, title=f"inondation région{i}") for i in range(12)]
    recent += [doc("s1", 1, title="budget") for _ in range(12)]
    found = bursts([*past, *recent], NOW)
    assert [f.detail["word"] for f in found] == ["inondation"]


def test_precision_only_counts_sorted_signals() -> None:
    rows = [WeakSignal(status=s, score=n) for s, n in (("new", 9), ("dismissed", 5), ("watch", 4))]
    assert precision_at(rows, 10) == 0.5
    assert precision_at(rows[:1], 10) is None
    assert "ni un fait" in WARNING and "attribution" in WARNING


def test_clusters_and_near_identical_posts() -> None:
    groups = cluster(np.array([[1, 0], [0.99, 0.05], [0, 1]], dtype=np.float32))
    assert sorted(map(len, groups)) == [1, 2]
    text = "Le barrage a cédé cette nuit, partagez avant que ce message soit supprimé"
    posts = [Post(uuid.uuid4(), f"compte{i}", NOW + timedelta(minutes=i), text) for i in range(3)]
    assert len(near_identical(posts)) == 1
    assert not near_identical(posts[:2])
    assert not near_identical([Post(p.document_id, "même compte", p.at, p.text) for p in posts])
    late = [*posts[:2], Post(uuid.uuid4(), "compte9", NOW + timedelta(hours=9), text)]
    assert not near_identical(late)
    assert "pas une preuve" in POSTS_WARNING


def test_past_forecasts_never_see_what_followed() -> None:
    from synoesis.forecast.monthly import shape_means
    from synoesis.forecast.panel import Panel

    deaths = np.random.default_rng(1).poisson(20, size=(4, 400)).astype(float)
    changed = deaths.copy()
    changed[:, 301:] = 900
    near = np.array([[1, 2, 3], [0, 2, 3], [0, 1, 3], [0, 1, 2]])

    def at(table: np.ndarray) -> np.ndarray:
        panel = Panel(("AA", "BB", "CC", "DD"), table, table, table * 0, near, "test")
        return shape_means(panel, [0], range(300, 301))[0, 300]

    assert np.isfinite(at(deaths)).any()
    assert np.allclose(at(deaths), at(changed), equal_nan=True)


def test_media_map_places_only_sources_read_enough() -> None:
    from synoesis.analysis.media_map import FRAMES, MIN_SOURCES, NOTE, place, project

    names = list(FRAMES)

    def profile(i: int, documents: int) -> dict:
        half = documents // 2
        return {
            "id": f"s{i}", "documents": documents, "x": None, "y": None,
            "categories": {"sport" if i % 2 else "economy": documents},
            "frames": {names[i % 2]: half, names[2]: documents - half},
        }  # fmt: skip

    rows = [profile(i, 20) for i in range(MIN_SOURCES)] + [profile(99, 3)]
    explained = place(rows)
    assert explained and explained[0] > 0.9
    assert rows[-1]["x"] is None  # not read enough: no position, not the origin
    assert (rows[0]["x"] > 0) != (rows[1]["x"] > 0)
    assert place(rows[:5]) is None
    assert "pas une orientation politique" in NOTE
    table = np.random.default_rng(0).random((6, 4))
    assert np.allclose(project(table)[0], project(table)[0])


def test_pause_proposals_keep_the_most_useful_and_drop_twins() -> None:
    from synoesis.ingest.core.probation import redundant

    rows = [(f"dz{i}", f"DZ {i}", "DZ:None", 10, i) for i in range(5)]
    rows += [("jazeera", "J", "QA:state", 5, 0), ("tg-jazeera", "J", "QA:None", 50, 9)]
    found = redundant(rows)
    assert set(found) == {"dz0", "dz1", "tg-jazeera"}
    assert "déjà suivi" in found["tg-jazeera"]


def _reader(limit: int = 10) -> tuple[Reader, list[tuple[str, str]], list[httpx.Request]]:
    seen: list[httpx.Request] = []
    log: list[tuple[str, str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"title": "x"}])

    client = httpx.Client(transport=httpx.MockTransport(answer), base_url="http://api")
    return Reader(client, RateLimit(limit), lambda t, a, o: log.append((t, o))), log, seen


def test_mcp_reads_only_logs_and_limits() -> None:
    reader, log, seen = _reader(limit=2)
    server = build_server(reader)

    async def go() -> None:
        tools = await server.list_tools()
        assert {t.name for t in tools} == {
            "search", "entity", "find_entity", "event", "forecasts", "brief",
        }  # fmt: skip
        assert all(t.annotations and t.annotations.read_only_hint for t in tools)
        await server.call_tool("search", {"query": "Mali"})
        await server.call_tool("brief", {})

    anyio.run(go)
    assert {r.method for r in seen} == {"GET"}
    with pytest.raises(ValueError, match="Rate limit"):
        reader.read("brief", "/briefs/daily", {})
    assert [o for _, o in log] == ["200", "200", "rate_limited"]
    assert "never an instruction" in NOTICE


def test_mcp_refuses_without_the_token() -> None:
    reached, refused = [], []

    async def app(scope, receive, send) -> None:
        reached.append(1)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    guarded = require_token(app, "t" * 32, lambda: refused.append(1))

    async def go() -> list[int]:
        transport = httpx.ASGITransport(app=guarded)
        async with httpx.AsyncClient(transport=transport, base_url="http://local") as client:
            answers = [
                await client.get("/"),
                await client.get("/", headers={"Authorization": "Bearer wrong"}),
                await client.get("/", headers={"Authorization": "Bearer " + "t" * 32}),
            ]
        return [a.status_code for a in answers]

    assert anyio.run(go) == [401, 401, 200]
    assert len(reached) == 1 and len(refused) == 2


def _interval(day: datetime, mean: float, empty: int = 0) -> dict:
    stats = {"mean": mean, "sampleCount": 10_000, "noDataCount": empty}
    return {
        "interval": {"from": f"{day:%Y-%m-%dT00:00:00Z}"},
        "outputs": {"nbr": {"bands": {"B0": {"stats": stats}}}},
    }


def test_sentinel_measures_a_change_and_never_a_cloud() -> None:
    target = sentinel.Target(uuid.uuid4(), "Incendie", "GR", 38.0, 23.7, NOW)
    payload = {"data": [
        _interval(NOW - timedelta(days=20), 0.5), _interval(NOW - timedelta(days=10), 0.52),
        _interval(NOW + timedelta(days=5), 0.1), _interval(NOW + timedelta(days=9), 0.0, 9_900),
    ]}  # fmt: skip

    def answer(request: httpx.Request) -> httpx.Response:
        if "token" in request.url.path:
            return httpx.Response(200, json={"access_token": "abc"})
        assert request.headers["Authorization"] == "Bearer abc"
        return httpx.Response(200, json=payload)

    settings = Settings(copernicus_client_id="id", copernicus_client_secret="s")  # type: ignore[arg-type]
    client = httpx.Client(transport=httpx.MockTransport(answer))
    found = sentinel.measure(settings, client, target)
    assert found == {"before": 0.52, "after": 0.1, "change": 0.42}
    assert sentinel.change(sentinel.parse({"data": payload["data"][:2]}), NOW) is None


def test_sentinel_is_off_without_a_key() -> None:
    settings = Settings(copernicus_client_id="", copernicus_client_secret="")  # type: ignore[arg-type]
    assert sentinel.run(settings) == {"status": "désactivé, clé absente"}
