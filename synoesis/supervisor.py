"""Starts again what no longer beats: `python -m synoesis.ops supervise`, run by a scheduled
task of Windows at logon and every two minutes.

It only knows the programs of Synoesis that `up` asked for. It never starts Docker, never
stops a container, and starts the data containers of this project only when Docker answers."""

from __future__ import annotations

import json
import logging
import socket
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psutil
from filelock import FileLock, Timeout

from synoesis.core import heartbeat
from synoesis.core.config import Settings

log = logging.getLogger(__name__)
WANTED = heartbeat.RUN / "wanted.json"
TASK = "Synoesis"


def wanted() -> list[str]:
    try:
        return list(json.loads(WANTED.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return []


def want(names: list[str], yes: bool) -> None:
    """`up` and `down` say what must run: a program stopped by hand stays stopped."""
    chosen = set(wanted()) | set(names) if yes else set(wanted()) - set(names)
    WANTED.parent.mkdir(parents=True, exist_ok=True)
    WANTED.write_text(json.dumps(sorted(chosen)), encoding="utf-8")


def _open(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), 3).close()
        return True
    except OSError:
        return False


def _alive(row: dict[str, Any]) -> bool:
    """Is the program that wrote this sign still the same one?"""
    try:
        began = datetime.fromisoformat(row["from"]).timestamp()
        return psutil.Process(row["pid"]).create_time() <= began + 5
    except (psutil.Error, KeyError, ValueError):
        return False


def data_ready(settings: Settings, start: bool = True) -> bool:
    port = urlsplit(settings.database_url).port or 5432
    if _open(port):
        return True
    if not start:
        return False
    from synoesis.ops import DATA, _docker_answers

    if not _docker_answers():
        return False
    subprocess.run(["docker", "compose", "up", "-d", "--wait", *DATA], check=False, timeout=200)
    return _open(port)


def saturated() -> bool:
    return psutil.virtual_memory().available < 600 * 2**20 or psutil.cpu_percent(1.0) > 95


def fault(name: str, started: psutil.Process | None, settings: Settings) -> str:
    """Why a program must be started again, or nothing."""
    if started is None:
        # The API or the worker may have started the models by themselves.
        row = heartbeat.read(name) if name in heartbeat.BEATING else None
        return "" if row and _alive(row) else "programme absent"
    age = time.time() - started.create_time()
    if name in heartbeat.BEATING:
        silent = heartbeat.silent_for(name)
        # A machine out of memory slows everything: a restart would load the models again and
        # make it worse. A program that has gone is started at once, one that is slow waits.
        patience = 4 if saturated() else 1
        if age > 180 * patience and (silent is None or silent > heartbeat.LATE * patience):
            return "ne bat plus"
    ports = {"front": 3200, "mcp": settings.mcp_port}
    if name in ports and age > 120 and not _open(ports[name]):
        return "port fermé"
    return ""


def supervise(settings: Settings, but: str = "") -> list[tuple[str, str]]:
    """One look at a time: the keeper and the scheduled task of Windows both come here. `but`:
    the program that asks, which does not judge itself."""
    heartbeat.RUN.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(heartbeat.RUN / "supervise.lock", timeout=0):
            return _supervise(settings, but)
    except Timeout:
        return []


def _supervise(settings: Settings, but: str) -> list[tuple[str, str]]:
    from synoesis.ops import _commands, _start, _started, _stop

    known = _commands()
    names = [n for n in known if n in wanted() and n != but]
    if not names:
        return []
    faults = {n: why for n in names if (why := fault(n, _started(n), settings))}
    if not faults:
        return []
    if not data_ready(settings):
        log.warning("Docker or the database does not answer: nothing is started")
        return []
    if 0 < _last_life() < psutil.boot_time():
        faults = {n: "redémarrage du PC" for n in faults}
    # Stopped by hand while this was looking: it stays stopped.
    faults = {n: why for n, why in faults.items() if n in wanted()}
    for name, why in faults.items():
        _stop(name)
        command, folder = known[name]
        _start(name, command, folder)
        heartbeat.note_restart(name, why)
        log.warning("%s started again: %s", name, why)
        time.sleep(2 if name == "models" else 0)
    _tell(settings, faults)
    return list(faults.items())


def _last_life() -> float:
    """Last sign of life of any program, as a time stamp."""
    rows = [heartbeat.read(n) for n in heartbeat.BEATING]
    return max((datetime.fromisoformat(r["last"]).timestamp() for r in rows if r), default=0.0)


def _tell(settings: Settings, faults: dict[str, str]) -> None:
    from synoesis.alerts.system import raise_alert
    from synoesis.core.db import session_scope

    try:
        with session_scope() as session:
            for name, why in faults.items():
                raise_alert(
                    session, settings, "restart", f"{name} a été relancé", why, "warning", name
                )
    except Exception as exc:  # the programs are up again: a lost alert must not undo it
        log.warning("restart not written in the alerts: %s", type(exc).__name__)


# --- scheduled task of Windows -------------------------------------------------------------------

_INSTALL = """
$ErrorActionPreference = 'Stop'
$a = New-ScheduledTaskAction -Execute '{python}' -Argument '-m synoesis.ops supervise' `
  -WorkingDirectory '{folder}'
$logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$often = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 2)
$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
$who = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive
Register-ScheduledTask -TaskName '{task}' -Action $a -Trigger $logon, $often -Settings $s `
  -Principal $who -Description 'Relance Synoesis quand un programme ne repond plus' -Force |
  Out-Null
"""


def install(python: Path, folder: Path) -> None:
    quiet = python.with_name("pythonw.exe")  # no window at each check
    script = _INSTALL.format(python=quiet if quiet.exists() else python, folder=folder, task=TASK)
    _powershell(script)


def remove() -> None:
    _powershell(f"Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false")


def _powershell(script: str) -> None:
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True, timeout=60
    )
