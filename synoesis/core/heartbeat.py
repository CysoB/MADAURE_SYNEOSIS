"""Sign of life of the long programs, and what it says of their availability.

Each program writes `var/run/beat/<name>.json` every 30 s. A program that starts again closes
the period of the one before it in `var/uptime.jsonl`: the hours up are measured, not guessed.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
RUN = Path("var/run")
PERIODS, RESTARTS = "uptime.jsonl", "restarts.jsonl"
BEAT_S = 30.0
LATE = timedelta(seconds=150)
BEATING = ("keeper", "worker", "models", "api")


def _file(name: str, run: Path) -> Path:
    return run / "beat" / f"{name}.json"


def read(name: str, run: Path = RUN) -> dict[str, Any] | None:
    try:
        row: dict[str, Any] = json.loads(_file(name, run).read_text(encoding="utf-8"))
        return row if {"from", "last"} <= row.keys() else None
    except (OSError, ValueError):
        return None


def _write(name: str, row: dict[str, Any], run: Path) -> None:
    path = _file(name, run)
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(f".{os.getpid()}")
    draft.write_text(json.dumps(row), encoding="utf-8")
    for _ in range(5):  # Windows refuses while another program reads the file
        try:
            draft.replace(path)
            return
        except PermissionError:
            time.sleep(0.1)
    draft.unlink(missing_ok=True)


def start(
    name: str, alive: Callable[[], bool] = lambda: True, run: Path = RUN, every: float = BEAT_S
) -> threading.Event:
    """Beat in the background while `alive` says yes. Set the returned event to stop."""
    stop = threading.Event()
    if before := read(name, run):
        with (run.parent / PERIODS).open("a", encoding="utf-8") as out:
            row = {"name": name, "from": before["from"], "to": before["last"]}
            out.write(json.dumps(row) + "\n")
    began = datetime.now(UTC).isoformat()

    def beat() -> None:
        while not stop.is_set() and alive():
            try:
                now = datetime.now(UTC).isoformat()
                _write(name, {"pid": os.getpid(), "from": began, "last": now}, run)
            except OSError as exc:
                log.warning("sign of life not written: %s", type(exc).__name__)
            stop.wait(every)

    threading.Thread(target=beat, daemon=True, name="heartbeat").start()
    return stop


def silent_for(name: str, run: Path = RUN, now: datetime | None = None) -> timedelta | None:
    row = read(name, run)
    return (now or datetime.now(UTC)) - datetime.fromisoformat(row["last"]) if row else None


def note_restart(name: str, cause: str, run: Path = RUN) -> None:
    run.mkdir(parents=True, exist_ok=True)
    row = {"at": datetime.now(UTC).isoformat("T", "seconds"), "name": name, "cause": cause}
    with (run.parent / RESTARTS).open("a", encoding="utf-8") as out:
        out.write(json.dumps(row, ensure_ascii=False) + "\n")


def _lines(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as lines:
        return [json.loads(line) for line in lines if line.strip()]


def availability(hours: float, run: Path = RUN, now: datetime | None = None) -> dict[str, Any]:
    """Share of the period each program was beating. A program never seen has no share."""
    now = now or datetime.now(UTC)
    since = now - timedelta(hours=hours)
    periods = _lines(run.parent / PERIODS)
    out: dict[str, Any] = {}
    for name in BEATING:
        spans = [(p["from"], p["to"]) for p in periods if p["name"] == name]
        if last := read(name, run):
            spans.append((last["from"], last["last"]))
        times = [(datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in spans]
        times = [(max(a, since), min(b + timedelta(seconds=BEAT_S), now)) for a, b in times]
        times = [(a, b) for a, b in times if b > a]
        if not times:
            out[name] = None
            continue
        # The measure starts with the first beat known, not before the mechanism existed.
        window = (now - min(a for a, _ in times)).total_seconds()
        up = sum((b - a).total_seconds() for a, b in times)
        out[name] = {"share": round(min(1.0, up / window), 4), "hours": round(window / 3600, 1)}
    restarts = [
        r for r in _lines(run.parent / RESTARTS) if datetime.fromisoformat(r["at"]) >= since
    ]
    return {"programs": out, "restarts": restarts[-50:]}
