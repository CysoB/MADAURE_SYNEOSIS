"""The tunable module: who computes, when a source is visited, what a setting costs."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from synoesis.core import resources as r
from synoesis.flow import capacity, machine
from synoesis.flow.collect import due
from synoesis.flow.engine import closed
from synoesis.flow.settings import PROFILES, FlowSettings, Follow, Hours, changed, with_profile
from synoesis.flow.sources import (
    Control,
    control_of,
    sheet_minutes,
    slowed,
    visit_minutes,
    weight_of,
)
from synoesis.ingest.core.models import SourceConfig
from synoesis.ingest.core.robots import RobotsDisallowed, RobotsUnreachable
from synoesis.ingest.core.runner import failure_kind, keep_new
from synoesis.ingest.core.sheet import complete
from synoesis.keeper import Keeper, Task

NOW = datetime(2027, 1, 4, 12, 0)  # a Monday


def row(group: str, rank: int, mb: int = 500, age: float = 0, cores: int = 1) -> r.Row:
    return r.Row.of(r.Need(group, group, mb, cores, rank, 0), time.time() - age)


# --- scheduler ---------------------------------------------------------------------------------


def test_light_tasks_run_together_and_heavy_ones_within_the_budget() -> None:
    budget = r.Budget(mb=1200, cores=4)
    held = [row("embed", r.FRESH, 600)]
    assert r.fits(row("analysis", r.FRESH, 500), held, budget) == ""
    assert r.fits(row("analysis", r.FRESH, 700), held, budget) == r.TOKENS
    assert r.fits(row("analysis", r.FRESH, 100, cores=4), held, budget) == r.CORES
    assert r.fits(row("analysis", r.FRESH, 5000), [], budget) == ""  # alone: slow, never stuck


def test_order_is_class_then_share_then_wait() -> None:
    budget, now = r.Budget(mb=600), time.time()
    fresh, old = row("embed", r.FRESH), row("translate", r.BACKLOG, age=60)
    ledger = r.Ledger(waiting=[fresh, old], used_at=now)
    assert r.verdict(old, ledger, budget) == r.URGENT
    assert r.verdict(fresh, ledger, budget) == ""
    rival = row("translate", r.FRESH)
    ledger = r.Ledger(waiting=[fresh, rival], used={"embed": 500.0, "translate": 10.0}, used_at=now)
    assert r.verdict(fresh, ledger, budget) == r.SHARE  # the other had less than its share
    assert r.verdict(rival, ledger, budget) == ""


def test_the_analysis_always_gets_its_least_share() -> None:
    """In v0.8 the collections passed first and the analysis had 8 % of the time."""
    budget, now = r.Budget(mb=600, analysis_min=0.4), time.time()
    fresh, backlog = row("embed", r.FRESH), row("analysis", r.BACKLOG)
    starved = r.Ledger(waiting=[fresh, backlog], used={"embed": 900, "analysis": 100}, used_at=now)
    assert r.verdict(backlog, starved, budget) == ""
    assert r.verdict(fresh, starved, budget) == r.URGENT
    question = row("other", r.QUESTION)
    starved.waiting.append(question)
    assert r.verdict(backlog, starved, budget) == r.URGENT  # but never before a question
    served = r.Ledger(waiting=[fresh, backlog], used={"embed": 100, "analysis": 900}, used_at=now)
    assert r.verdict(backlog, served, budget) == r.URGENT


def test_a_big_task_that_waited_long_keeps_the_room_for_itself() -> None:
    budget = r.Budget(mb=1200)
    held, small = [row("embed", r.FRESH, 600)], row("embed", r.BACKLOG, 300)
    big = row("translate", r.FRESH, 1000)
    assert r.verdict(small, r.Ledger(held, [big]), budget) == ""
    big.since -= 300
    assert r.verdict(small, r.Ledger(held, [big]), budget) == r.URGENT


def test_the_ledger_forgets_the_programs_that_died(tmp_path: Path) -> None:
    places, dead = r.Places(tmp_path), row("embed", r.FRESH)
    dead.pid = 2**30
    places.change(lambda ledger: ledger.held.append(dead))
    assert places.change(lambda ledger: len(ledger.held)) == 0


# --- settings ----------------------------------------------------------------------------------


def test_profiles_stay_within_the_machine() -> None:
    small = {"memory_mb": 7900, "cores": 2, "gpu": None}
    light = with_profile(FlowSettings(), "léger", small)
    assert (light.memory_mb, light.cores, light.translate_scope) == (3072, 2, "titres")
    forced = with_profile(FlowSettings(), "puissant", small)
    assert forced.memory_mb <= 7900 * 0.75 and forced.cores == 2 and not forced.gpu
    assert light.follow == FlowSettings().follow  # what belongs to the user is left alone
    for values in PROFILES.values():
        FlowSettings.model_validate(values)


def test_the_profile_follows_the_machine_and_its_measures() -> None:
    def pc(**more: Any) -> dict[str, Any]:
        return {"memory_mb": 16_000, "cores": 8, "gpu": None, **more}

    assert machine.suggest(pc()) == "standard"
    assert machine.suggest(pc(memory_mb=8000)) == "léger"
    assert machine.suggest(pc(), analysed_per_hour=120) == "léger"
    assert machine.suggest(pc(gpu={"usable": True})) == "puissant"
    assert machine.suggest(pc(gpu={"usable": False})) == "standard"


@pytest.mark.parametrize(
    "bad",
    [
        {"shares": {"embed": 0}}, {"steps": {"cuisine": "on"}}, {"freshness": {"agence": 1}},
        {"memory_mb": 100}, {"follow": {"countries": ["Mali"]}}, {"inconnu": 1},
    ],
)  # fmt: skip
def test_wrong_settings_are_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        FlowSettings.model_validate(bad)


def test_a_setting_that_is_partly_given_keeps_the_rest_and_says_what_changed() -> None:
    new = FlowSettings.model_validate({"shares": {"analysis": 70}})
    assert new.shares == {"embed": 20, "analysis": 70, "translate": 15, "other": 10}
    found = changed(FlowSettings().model_dump(), new.model_dump())
    assert found == {"shares.analysis": [55, 70]}
    assert FlowSettings.model_validate(new.model_dump(mode="json")) == new  # export, import


def test_hours_over_midnight_and_what_they_stop() -> None:
    night = Hours(enabled=True, start="22:00", end="06:00", days=[0], mode="pause")
    assert night.inside(datetime(2027, 1, 4, 23, 0)) and night.inside(datetime(2027, 1, 5, 5, 0))
    assert not night.inside(datetime(2027, 1, 5, 23, 0))
    on = FlowSettings(analyse=True, hours=Hours(enabled=True))
    assert on.duty(NOW) == 0.25 and on.duty(NOW.replace(hour=22)) == 1.0
    assert closed("translate", on, NOW) and not closed("rules", on, NOW)
    assert closed("rules", FlowSettings(analyse=False), NOW) == "analyse en pause"
    off = FlowSettings.model_validate({"analyse": True, "steps": {"entities": "off"}})
    assert closed("entities", off, NOW) == "étape désactivée" and not closed("rules", off, NOW)


# --- sources -----------------------------------------------------------------------------------


def feed(**more: Any) -> SourceConfig:
    base = {
        "id": "essai", "kind": "rss", "language": "fr", "url": "https://exemple.org/rss",
        "schedule": "10 */3 * * *", "source_kind": "média", "license": "essai",
    }  # fmt: skip
    return complete(SourceConfig.model_validate({**base, **more}))


def test_visits_follow_the_freshness_asked_within_the_quota() -> None:
    flow = FlowSettings()
    assert sheet_minutes("10 */3 * * *") == 180 and sheet_minutes("5,35 * * * *") == 30
    assert visit_minutes(feed(), Control(), flow, 2.0, NOW) == 30
    assert visit_minutes(feed(), Control(), flow, 0.0, NOW) == 180  # brings nothing
    assert visit_minutes(feed(), Control(priority="haute"), flow, 0.0, NOW) == 15
    assert visit_minutes(feed(), Control(interval_min=60), flow, 2.0, NOW) == 60
    assert visit_minutes(feed(quota_value=10), Control(priority="haute"), flow, 9, NOW) >= 288


def test_the_backlog_slows_the_sources_that_matter_least_only() -> None:
    assert slowed(30, "haute", 10_000, 300) == 30
    assert slowed(30, "basse", 200, 300) == 30
    assert slowed(30, "basse", 900, 300) == 90
    assert slowed(30, "normale", 600, 300) == 30 and slowed(30, "normale", 3000, 300) == 60
    assert slowed(180, "basse", 10_000, 300) == 360  # bounded: the feed is read before it turns


def source(name: str, last_min: float, **control: Any) -> Any:
    return SimpleNamespace(
        id=name, control=control, fetch_state={},
        last_run_at=datetime.now(UTC) - timedelta(minutes=last_min),
    )  # fmt: skip


def test_priority_sources_are_visited_first_and_troubled_ones_left_in_peace() -> None:
    rows = [(source("a", 40), 30), (source("b", 31, priority="haute"), 30), (source("c", 5), 30)]
    sick = source("d", 100)
    sick.fetch_state = {"failures": 3}
    visits, slow = due([*rows, (sick, 30)], 0, 300, datetime.now(UTC))
    assert [v.source_id for v in visits] == ["b", "a"] and slow == 0
    assert control_of(SimpleNamespace(control={"priority": "??"})) == Control()  # type: ignore[arg-type]


def test_a_followed_subject_goes_first_whatever_its_source() -> None:
    follow = Follow(countries=["ml"], regions=["Asie de l'Est"], actors=["Wagner", "مالي"])

    def weight(text: str = "", countries: tuple[str, ...] = (), source: str = "basse") -> int:
        return weight_of(source, follow, countries=countries, language="fr", text=text)

    assert weight(countries=("ML",)) == 2 and weight(countries=("JP",)) == 2
    assert weight("Le groupe Wagner se retire") == 2 and weight("Wagnérien") == 0
    assert weight("rien", source="normale") == 1


def test_what_is_over_the_cap_is_left_for_the_next_visit() -> None:
    items = [
        SimpleNamespace(
            url=f"https://exemple.org/{i}", published_at=datetime(2027, 1, 1, i, tzinfo=UTC)
        )
        for i in range(6)
    ]
    session: Any = SimpleNamespace(scalars=lambda _: ["https://exemple.org/0"])
    kept, left = keep_new(session, items, 2)  # type: ignore[arg-type]
    assert [i.url[-1] for i in kept] == ["5", "4", "0"] and left == 3  # the known one passes


def test_a_site_that_is_down_is_not_a_site_that_refuses(make_ctx: Any, web: Any) -> None:
    def status(code: int) -> httpx.HTTPStatusError:
        request = httpx.Request("GET", "https://exemple.org")
        return httpx.HTTPStatusError("x", request=request, response=httpx.Response(code))

    assert failure_kind(RobotsDisallowed("x")) == "refus"
    assert failure_kind(RobotsUnreachable("x")) == "injoignable"
    assert failure_kind(httpx.ConnectTimeout("x")) == "injoignable"
    assert [failure_kind(status(c)) for c in (403, 429, 503)] == [
        "refus", "limite de débit", "erreur serveur",
    ]  # fmt: skip
    ctx, _ = make_ctx()
    answers = {"down": httpx.ConnectError("x"), "no": "User-agent: *\nDisallow: /"}
    ctx.robots.client = SimpleNamespace(get=lambda url, **_: _answer(answers, url))
    with pytest.raises(RobotsUnreachable):
        ctx.robots.check("https://down/rss")
    with pytest.raises(RobotsDisallowed):
        ctx.robots.check("https://no/rss")


def _answer(answers: dict[str, Any], url: str) -> Any:
    found = answers[url.split("/")[2]]
    if isinstance(found, Exception):
        raise found
    return httpx.Response(200, text=found)


# --- what a setting costs ----------------------------------------------------------------------

STEPS = {
    "embed": {"per_minute": 60, "mb": 600}, "entities": {"per_minute": 40, "mb": 700},
    "rules": {"per_minute": 40, "mb": 500}, "translate": {"per_minute": 30, "mb": 1300},
}  # fmt: skip
SOURCES = [
    {"family": "média", "priority": "normale", "minutes": 30, "per_hour": 400.0,
     "mode": "complet", "language": "fr"},
    {"family": "agence", "priority": "normale", "minutes": 180, "per_hour": 80.0,
     "mode": "complet", "language": "en"},
]  # fmt: skip


def test_the_estimate_says_what_a_setting_costs() -> None:
    good = capacity.estimate(
        FlowSettings(collect=True, analyse=True), STEPS, SOURCES, 1000, 1800, NOW
    )
    assert good["incoming_per_hour"] == 480 and good["analysis_per_hour"] > 480
    assert good["hours_to_clear"] and good["margin_per_hour"] > 0
    late = {f["family"]: f["tenable"] for f in good["freshness"]}
    assert late == {"média": True, "agence": False}
    slow = capacity.estimate(
        FlowSettings(collect=True, analyse=True, intensity=10, memory_mb=2048),
        STEPS, SOURCES, 0, 1800, NOW,
    )  # fmt: skip
    assert slow["margin_per_hour"] < 0
    assert any("de plus par heure" in w for w in slow["warnings"])
    assert any(w.startswith("Mémoire") for w in slow["warnings"])
    blind = capacity.estimate(FlowSettings(collect=True, analyse=True), {}, SOURCES, 5, 1800, NOW)
    assert blind["analysis_per_hour"] is None and blind["hours_to_clear"] is None  # not zero


# --- keeper ------------------------------------------------------------------------------------


def test_a_daily_task_is_due_a_day_after_it_ran_even_through_restarts(tmp_path: Path) -> None:
    ran: list[int] = []
    ready = [False]
    file = tmp_path / "last.json"
    tasks = [Task("day", 86_400, lambda: ran.append(1), lambda: ready[0])]
    keeper = Keeper(tasks, file)
    now = time.time()
    assert keeper.due(now) == []  # paused: still due
    ready[0] = True
    keeper.run(keeper.due(now)[0])
    again = Keeper(tasks, file)
    assert again.due(now + 3600) == [] and len(again.due(now + 90_000)) == 1

    def fails() -> None:
        raise RuntimeError

    broken = Keeper([Task("bad", 86_400, fails)], tmp_path / "other.json")
    broken.run(broken.tasks[0])
    assert broken.due(now) == [] and broken.due(now + 700)  # tried again soon, not in a day


# --- requests to the language models -------------------------------------------------------------


def test_a_share_is_a_guarantee_and_a_paused_use_claims_nothing() -> None:
    from synoesis.llm.shares import claimed, spent, use_of

    shares = {"claims": 45, "titles": 15, "investigations": 30, "benches": 10}
    assert not spent("claims", {"claims": 40}, 50, 100, shares)  # within its own share
    assert spent("claims", {"claims": 45}, 40, 100, shares)  # the rest belongs to the others
    assert not spent("claims", {"claims": 45, "investigations": 30}, 20, 100, shares)
    paused = claimed(FlowSettings(analyse=False, llm_shares=shares))
    assert paused["claims"] == paused["titles"] == 0
    assert [use_of(p) for p in ("claims", "translate", "t2.research", "eval.seed")] == [
        "claims", "titles", "investigations", "benches",
    ]  # fmt: skip


def test_real_work_corrects_the_calibration(tmp_path: Path) -> None:
    import json

    line = {
        "task": "rules", "group": "analysis", "documents": 200, "seconds": 600,
        "ended_at": datetime.now(UTC).isoformat(),
    }  # fmt: skip
    path = tmp_path / "heavy.jsonl"
    path.write_text(json.dumps(line) + "\n" + json.dumps({**line, "task": "embed", "documents": 9}))
    seen = capacity.measured_rates(path)
    assert seen == {"rules": 20.0}
    steps = {"rules": {"per_minute": 99, "mb": 1}, "embed": {"per_minute": 50, "mb": 2}}
    got = capacity.known_rates(steps, seen)
    assert got["rules"] == {"per_minute": 20.0, "mb": 1} and got["embed"]["per_minute"] == 50


def test_a_ledger_that_is_late_makes_a_task_wait_and_never_fail(tmp_path: Path) -> None:
    from filelock import Timeout

    places = r.Places(tmp_path)
    real, late = places.change, [2]

    def change(edit: Any) -> Any:
        if late[0]:
            late[0] -= 1
            raise Timeout("ledger.lock")
        return real(edit)

    places.change = change  # type: ignore[method-assign]
    need = r.Need("x", mb=10)
    place = r.Place(places, need, r.Row.of(need, time.time()), lambda: r.Budget(floor_mb=0))
    place.enter(load_mb=0)
    assert set(place.waits) == {"registre occupé"}
    late[0] = 3
    place.leave()
    assert places.read().held == []


def test_big_stages_take_turns_when_the_machine_is_short_of_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    places, budget = r.Places(tmp_path), r.Budget(mb=5000, cores=8, floor_mb=0)
    rows = [
        r.Row.of(r.Need("entities", "analysis", 1151, 2), 1.0),
        r.Row.of(r.Need("embed", "embed", 671, 2), 2.0),
        r.Row.of(r.Need("collecte", "other", 50, 1), 3.0),
    ]
    monkeypatch.setattr(r, "available_mb", lambda: 900)
    assert [places.ask(row, budget, 0) for row in rows] == ["", r.ALONE, ""]
    assert [w.task for w in places.read().waiting] == ["embed"]  # seen by the others: its turn
    monkeypatch.setattr(r, "available_mb", lambda: 6000)
    assert places.ask(rows[1], budget, 0) == ""


def test_titles_already_read_are_not_read_again(tmp_path: Path) -> None:
    from synoesis.analysis.media_map import remembered

    asked: list[list[str]] = []

    class Model:
        model_name = "m"

        def embed(self, texts: list[str]) -> list[list[float]]:
            asked.append(texts)
            return [[float(len(t)), 1.0] for t in texts]

    path = tmp_path / "v.npz"
    assert remembered(Model(), ["un", "deux", "un"], path).tolist() == [[2, 1], [4, 1], [2, 1]]
    assert remembered(Model(), ["deux", "trois"], path).tolist() == [[4, 1], [5, 1]]
    assert asked == [["un", "deux"], ["trois"]]


def test_a_machine_without_memory_is_not_an_unreadable_article(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    import uuid

    from fastapi.testclient import TestClient

    from synoesis.flow.engine import Engine, Stage, lost
    from synoesis.models import client, server

    def full(_: list[str]) -> Any:
        raise RuntimeError("[ONNXRuntimeError] : 1 : FAIL : bad allocation")

    monkeypatch.setattr(server.house, "embed", full)
    monkeypatch.setattr(client, "MEMORY_WAITS_S", (0.0, 0.0))
    models = client.Models("http://models")
    models._http = TestClient(server.app, "http://models", raise_server_exceptions=False)  # type: ignore[assignment]
    with pytest.raises(client.ModelsBusy):
        models.embed(["x"])
    assert models._local is None  # no second copy on a machine that lacks memory

    article, stop = uuid.uuid4(), threading.Event()
    with pytest.raises(client.ModelsBusy):
        lost([article], [f"{article}: ModelsBusy: the machine has no memory left"])
    stage = Stage("entities", lambda *_: [], lambda _: set())
    engine = Engine([stage], stop)

    def turn(_: Stage) -> float:
        stop.set()
        raise client.ModelsBusy

    monkeypatch.setattr(engine, "turn", turn)
    engine.loop(stage)
    assert (stage.state["reason"], stage.failed) == (r.MACHINE, {})


def test_the_translation_keeps_to_its_share_when_stages_take_turns() -> None:
    from synoesis.flow.engine import rest_s

    flow, now = FlowSettings(intensity=100), datetime(2027, 1, 4, 12)
    assert rest_s(120, flow, now, alone=False) == 20
    assert rest_s(120, flow, now, alone=True) == pytest.approx(680)  # 15 % of the time


def test_a_busy_machine_delays_a_stage_and_never_bars_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(r, "available_mb", lambda: 700)
    assert [r.still_asked(1000, s) for s in (0, 60, 120, 9999)] == [1000, 500, 0, 0]
    need, places = r.Need("entities", "analysis", 1151, 2), r.Places(tmp_path)
    row = r.Row.of(need, time.time())
    assert places.ask(row, r.Budget(mb=5000), r.still_asked(1151, 0)) == r.MACHINE
    assert places.ask(row, r.Budget(mb=5000), r.still_asked(1151, 100)) == ""
    monkeypatch.setattr(r, "available_mb", lambda: 200)  # the floor holds, whatever the wait
    places.leave(row, 0)
    assert places.ask(row, r.Budget(mb=5000), 0) == r.MACHINE


def test_the_memory_budget_is_the_one_of_the_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    from synoesis import system
    from synoesis.flow import settings as flow

    monkeypatch.setattr(system, "programs", lambda: ({"worker": 900}, {"worker": 1400}))
    monkeypatch.setattr(system, "containers", lambda: {"redis": 10})
    monkeypatch.setattr(flow, "current", lambda: flow.FlowSettings(memory_mb=3072))
    found = system.memory()
    assert (found["budget_mb"], found["total_mb"], found["reserved_mb"]) == (3072, 910, 1410)
