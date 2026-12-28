"""One heavy task at a time, across programs."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from filelock import Timeout

from synoesis.core.heavy import JOURNAL, heavy_task

_HOLD = """
import sys, time
from pathlib import Path
from synoesis.core.heavy import heavy_task
with heavy_task("other", Path(sys.argv[1])):
    print("held", flush=True)
    time.sleep(30)
"""


def test_two_programs_never_hold_the_place_together(tmp_path: Path) -> None:
    other = subprocess.Popen(
        [sys.executable, "-c", _HOLD, str(tmp_path)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert other.stdout is not None
        assert other.stdout.readline().strip() == "held"
        with pytest.raises(Timeout), heavy_task("mine", tmp_path, wait=0.3):
            pass
    finally:
        other.kill()  # a program that dies frees the place
        other.wait()
        time.sleep(0.2)
    with heavy_task("mine", tmp_path, wait=5):
        pass
    row = json.loads((tmp_path / JOURNAL).read_text(encoding="utf-8").splitlines()[-1])
    assert row["task"] == "mine" and row["peak_mb"] > 0


def test_the_task_that_waits_for_longer_goes_first(tmp_path: Path) -> None:
    import time

    import pytest
    from filelock import Timeout

    from synoesis.core.heavy import WAITERS, heavy_task

    (tmp_path / WAITERS).mkdir()
    sign = tmp_path / WAITERS / "1-1.normal"
    sign.write_text(repr(time.time() - 60), encoding="utf-8")
    with pytest.raises(Timeout), heavy_task("collecte", tmp_path, wait=0):
        pass
    with heavy_task("enquête", tmp_path, wait=0, urgent=True):
        pass
    sign.write_text(repr(time.time() + 60), encoding="utf-8")  # it came later
    with heavy_task("collecte", tmp_path, wait=0):
        pass


def test_a_long_task_does_not_give_way_after_each_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    from synoesis.core import heavy

    (tmp_path / heavy.WAITERS).mkdir()
    with heavy.heavy_task("enrich", tmp_path):
        (tmp_path / heavy.WAITERS / "1-1.normal").write_text(repr(time.time()), encoding="utf-8")
        assert not heavy.give_way()
        monkeypatch.setattr(heavy, "TURN_S", 0.0)
        assert heavy.give_way()
        assert not heavy.give_way(lambda: None)  # models to load again: only for an investigation
