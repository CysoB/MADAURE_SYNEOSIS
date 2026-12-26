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
