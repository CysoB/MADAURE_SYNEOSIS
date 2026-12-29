from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from synoesis import supervisor
from synoesis.core import heartbeat
from synoesis.core.config import Settings


def test_a_program_beats_only_while_it_lives(tmp_path: Path) -> None:
    run, living = tmp_path / "run", [True]
    heartbeat.start("worker", lambda: living[0], run, every=0.05)
    time.sleep(0.3)
    first = heartbeat.read("worker", run)
    assert first and heartbeat.silent_for("worker", run) < timedelta(seconds=1)  # type: ignore[operator]
    living[0] = False
    time.sleep(0.2)
    stopped = heartbeat.read("worker", run)
    time.sleep(0.2)
    assert heartbeat.read("worker", run) == stopped


def test_availability_counts_the_holes(tmp_path: Path) -> None:
    run, now = tmp_path / "run", datetime(2026, 12, 29, 12, tzinfo=UTC)
    (run / "beat").mkdir(parents=True)

    def at(hour: float) -> str:
        return (now - timedelta(hours=hour)).isoformat()

    (tmp_path / heartbeat.PERIODS).write_text(
        json.dumps({"name": "worker", "from": at(10), "to": at(6)}) + "\n", encoding="utf-8"
    )
    (run / "beat" / "worker.json").write_text(
        json.dumps({"pid": 1, "from": at(5), "last": at(0)}), encoding="utf-8"
    )
    found = heartbeat.availability(24, run, now)["programs"]
    assert found["worker"]["hours"] == 10
    assert 0.90 <= found["worker"]["share"] <= 0.91
    assert found["api"] is None  # never seen: no figure, and not zero


@pytest.mark.parametrize(
    ("silent", "age", "expected"),
    [(20, 999, ""), (400, 999, "ne bat plus"), (400, 60, ""), (None, 999, "ne bat plus")],
)
def test_the_supervisor_sees_a_silent_program(
    monkeypatch: pytest.MonkeyPatch, silent: int | None, age: int, expected: str
) -> None:
    gap = None if silent is None else timedelta(seconds=silent)
    monkeypatch.setattr(heartbeat, "silent_for", lambda name: gap)
    monkeypatch.setattr(supervisor, "saturated", lambda: False)
    process = SimpleNamespace(create_time=lambda: time.time() - age)
    assert supervisor.fault("worker", process, Settings()) == expected  # type: ignore[arg-type]
    # Slow machine: a slow program is left alone, a missing one is not.
    monkeypatch.setattr(supervisor, "saturated", lambda: True)
    if silent == 400:
        assert supervisor.fault("worker", process, Settings()) == ""  # type: ignore[arg-type]
    monkeypatch.setattr(heartbeat, "read", lambda name: None)
    assert supervisor.fault("worker", None, Settings()) == "programme absent"


def test_a_program_stopped_by_hand_stays_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(supervisor, "WANTED", tmp_path / "wanted.json")
    supervisor.want(["worker", "api"], True)
    supervisor.want(["worker"], False)
    assert supervisor.wanted() == ["api"]
