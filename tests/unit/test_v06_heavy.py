"""The budget of memory is shared by every program."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from filelock import Timeout

from synoesis.core import resources
from synoesis.core.heavy import JOURNAL, give_way, heavy_task, running
from synoesis.core.resources import Need

_HOLD = """
import sys, time
from pathlib import Path
from synoesis.core.heavy import heavy_task
from synoesis.core.resources import Need
with heavy_task("other", Path(sys.argv[1]), need=Need("other", mb=1500, load_mb=0)):
    print("held", flush=True)
    time.sleep(30)
"""


def test_two_programs_share_one_budget_and_a_dead_one_frees_its_place(tmp_path: Path) -> None:
    other = subprocess.Popen(
        [sys.executable, "-c", _HOLD, str(tmp_path)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert other.stdout is not None
        assert other.stdout.readline().strip() == "held"
        big = Need("mine", mb=1000, load_mb=0)
        with pytest.raises(Timeout), heavy_task("mine", tmp_path, wait=0.3, need=big):
            pass
        with heavy_task("small", tmp_path, wait=2, need=Need("small", mb=400, load_mb=0)):
            assert running(tmp_path) == "other, small"  # side by side, unlike the lock of v0.8
    finally:
        other.kill()
        other.wait()
        time.sleep(0.2)
    with heavy_task("mine", tmp_path, wait=5, need=big):
        pass
    row = json.loads((tmp_path / JOURNAL).read_text(encoding="utf-8").splitlines()[-1])
    assert row["task"] == "mine" and row["peak_mb"] > 0


def test_a_long_task_gives_way_after_its_turn_or_to_a_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from synoesis.core import heavy

    wide = Need("translate", "translate", 1500, 1, resources.BACKLOG, 0)
    with heavy_task("translate", tmp_path, need=wide):
        places = resources.Places(tmp_path)

        def waits(rank: int) -> None:
            row = resources.Row.of(Need("x", "analysis", 1000, 1, rank, 0), time.time())
            places.change(lambda ledger: setattr(ledger, "waiting", [row]))

        waits(resources.FRESH)
        assert not give_way()  # its turn has just begun
        monkeypatch.setattr(heavy, "TURN_S", 0.0)
        assert not give_way(lambda: None)  # models to load again: only for a question
        waits(resources.QUESTION)
        assert give_way(lambda: None)
