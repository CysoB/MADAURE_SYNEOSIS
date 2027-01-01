"""`python -m synoesis.ops`: run the platform, look after it. Works the same with or without make.

Only the containers of this project and the programs started here are ever touched."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import psutil
import typer
from filelock import FileLock
from rich.console import Console
from rich.table import Table

from synoesis.core.config import get_settings
from synoesis.supervisor import want

app = typer.Typer(help="Run and maintain SYNOESIS", no_args_is_help=True)
console = Console()
RUN = Path("var/run")
LOGS = Path("var/logs")
DATA = ["postgres", "minio", "redis", "weaviate"]
FRONT = Path("frontend")


@app.command("env-check")
def env_check() -> None:
    """State of every variable of `.env`, with a small real call. Never a value."""
    from synoesis.envcheck import run

    colours = {"présente": "green", "absente": "yellow", "invalide": "red"}
    table = Table("variable", "état", "détail", "sert à", title="Variables")
    results = run(get_settings())
    for r in results:
        table.add_row(r.name, f"[{colours[r.state]}]{r.state}[/]", r.detail, r.use)
    console.print(table)
    if any(r.state == "invalide" for r in results):
        raise typer.Exit(1)


@app.command("gen-secrets")
def gen_secrets(
    replace_examples: bool = typer.Option(False, help="Also change the example values"),
) -> None:
    """Fill the missing local secrets of `.env`. Nothing is shown."""
    from synoesis.envcheck import generate

    path = Path(".env")
    if not path.exists():
        shutil.copy(".env.example", path)
        console.print(".env créé depuis .env.example")
    listed = subprocess.run(
        ["docker", "volume", "ls", "--format", "{{.Name}}"], capture_output=True, text=True
    )
    # Docker silent: the database is taken as existing, its password stays.
    exists = listed.returncode != 0 or "synoesis_pgdata" in listed.stdout.split()
    for name, done in generate(path, replace_examples, exists).items():
        console.print(f"{name} : {done}")


@app.command()
def models(
    work: Path = typer.Option(Path("var/quant"), help="Large temporary files (4 GB)"),
    only: str = typer.Option("", help="embed, rerank, nli, ner or guard"),
) -> None:
    """Build the small local models in var/models from their published weights."""
    from synoesis.models.quantise import build

    build(Path("var/models"), work, only.split(",") if only else None)


# --- programs on the host -----------------------------------------------------------------------


def _python() -> str:
    """The scheduled task runs without a window (pythonw); the programs it starts do not."""
    return str(
        Path(sys.executable).with_name(Path(sys.executable).name.replace("pythonw", "python"))
    )


def _commands() -> dict[str, tuple[list[str], Path]]:
    s = get_settings()
    front = FRONT / "node_modules/next/dist/bin/next"
    here = Path.cwd()
    # Read-only access for another assistant, on this machine: only with a token in .env.
    token = s.mcp_token.get_secret_value()
    mcp = {"mcp": ([_python(), "-m", "synoesis.cli", "mcp"], here)} if len(token) >= 24 else {}
    return {
        "models": ([_python(), "-m", "synoesis.models.server"], here),
        "api": (
            [_python(), "-m", "uvicorn", "synoesis.api.main:app", "--host", "127.0.0.1",
             "--port", str(s.api_port), "--no-access-log"], here,
        ),
        "keeper": ([_python(), "-m", "synoesis.keeper"], here),
        "worker": ([_python(), "-m", "synoesis.worker"], here),
        "front": (
            [shutil.which("node") or "node", str(front.resolve()), "start", "--hostname",
             "127.0.0.1", "--port", "3200"], here / FRONT,
        ),
        **mcp,
    }  # fmt: skip


def _started(name: str) -> psutil.Process | None:
    """The program written in the pid file, if it is still the same one."""
    try:
        note = json.loads((RUN / f"{name}.json").read_text(encoding="utf-8"))
        process = psutil.Process(note["pid"])
        return process if abs(process.create_time() - note["created"]) < 2 else None
    except (OSError, ValueError, KeyError, psutil.Error):
        return None


def _start(name: str, command: list[str], folder: Path) -> str:
    if _started(name):
        return "déjà en marche"
    RUN.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    # Two starts at once (a command and the supervisor) must not give two programs.
    with FileLock(RUN / f"{name}.lock", timeout=60):
        return _launch(name, command, folder)


def _launch(name: str, command: list[str], folder: Path) -> str:
    if _started(name):
        return "déjà en marche"
    log = LOGS / f"{name}.out"  # errors at start only: the log itself is {name}.log, rotated
    log_file = str((LOGS / f"{name}.log").resolve())
    env = {**os.environ, "PYTHONUTF8": "1", "SYNOESIS_LOG_FILE": log_file}
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    with log.open("wb") as out:
        process = subprocess.Popen(
            command, cwd=folder, env=env, stdout=out, stderr=out, stdin=subprocess.DEVNULL,
            creationflags=flags, start_new_session=sys.platform != "win32",
        )  # fmt: skip
    note = {"pid": process.pid, "created": psutil.Process(process.pid).create_time()}
    (RUN / f"{name}.json").write_text(json.dumps(note), encoding="utf-8")
    return "démarré"


def _stop(name: str) -> str:
    process = _started(name)
    if process is None:
        return "arrêté"
    family = [*process.children(recursive=True), process]
    for p in family:
        try:
            p.terminate()
        except psutil.Error:
            continue
    _, alive = psutil.wait_procs(family, timeout=15)
    for p in alive:
        p.kill()
    (RUN / f"{name}.json").unlink(missing_ok=True)
    return "arrêté"


def _names(only: str) -> list[str]:
    known = list(_commands())
    chosen = [n.strip() for n in only.split(",") if n.strip()] or known
    if unknown := set(chosen) - set(known):
        raise typer.BadParameter(f"inconnu : {', '.join(sorted(unknown))}")
    return [n for n in known if n in chosen]


def _docker_answers() -> bool:
    try:
        # Not `docker info`: it reads every container and takes over 30 s on a busy machine.
        asked = ["docker", "version", "--format", "{{.Server.Version}}"]
        return subprocess.run(asked, capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@app.command()
def up(
    only: str = typer.Option("", help="models, api, keeper, worker, front, mcp (all by default)"),
) -> None:
    """Start the data containers, then the programs that are not running yet."""
    if not _docker_answers():
        console.print("[red]Docker ne répond pas : le démarrer, puis relancer cette commande.[/]")
        raise typer.Exit(1)
    subprocess.run(["docker", "compose", "up", "-d", "--wait", *DATA], check=True)
    subprocess.run([_python(), "-m", "alembic", "upgrade", "head"], check=True)
    for name in _names(only):
        command, folder = _commands()[name]
        if name == "front" and not (FRONT / ".next/BUILD_ID").exists():
            console.print("front : pas encore construit (pnpm --dir frontend build)")
            continue
        want([name], True)
        console.print(f"{name} : {_start(name, command, folder)}")
        time.sleep(2 if name == "models" else 0)


@app.command()
def down(
    only: str = typer.Option("", help="models, api, keeper, worker, front, mcp (all by default)"),
    data: bool = typer.Option(False, help="Also stop the data containers of this project"),
) -> None:
    """Stop the programs started by `up`. The other containers of the machine are not touched."""
    want(_names(only), False)  # first: the supervisor must not start them again
    for name in reversed(_names(only)):
        console.print(f"{name} : {_stop(name)}")
    if data:
        subprocess.run(["docker", "compose", "stop", *DATA], check=True)


@app.command()
def status() -> None:
    """Services, queues, memory, disk, last backup."""
    from synoesis.system import problems, state

    found = state(get_settings())
    table = Table("quoi", "état", title="SYNOESIS")
    for name, value in found["services"].items():
        table.add_row(name, "[green]ok[/]" if value == "ok" else f"[red]{value}[/]")
    m, d, b = found["memory"], found["disk"], found["backups"]
    table.add_row(
        "mémoire",
        f"{m.get('total_mb')} / {m.get('budget_mb')} Mo, {m.get('available_mb')} Mo libres",
    )
    table.add_row("disque", f"{d.get('free_gb')} Go libres")
    table.add_row("sauvegarde", f"{b.get('last') or 'aucune'}")
    table.add_row("sources", json.dumps(found["connectors"].get("states", {}), ensure_ascii=False))
    table.add_row("files", json.dumps(found["queues"], ensure_ascii=False))
    console.print(table)
    for _, _, sentence in problems(found):
        console.print(f"[yellow]- {sentence}[/]")


@app.command("flow")
def flow_command(
    collect: str = typer.Option("", help="on | off"),
    analyse: str = typer.Option("", help="on | off"),
    profile: str = typer.Option("", help="léger | standard | puissant | personnalisé"),
) -> None:
    """Pause or resume the collection and the analysis, change profile. Applied within seconds;
    backups and alerts are not concerned."""
    from synoesis.core.db import session_scope
    from synoesis.flow import settings as flow
    from synoesis.flow.machine import detect

    with session_scope() as session:
        new = flow.load(session)
        if profile:
            if profile not in (*flow.PROFILES, "personnalisé"):
                raise typer.BadParameter("léger, standard, puissant ou personnalisé")
            new = flow.with_profile(new, profile, detect())
        for name, value in (("collect", collect), ("analyse", analyse)):
            if value not in ("", "on", "off"):
                raise typer.BadParameter("on ou off")
            if value:
                new = new.model_copy(update={name: value == "on"})
        found = flow.save(session, new, "ops")
    for key, (old, value) in found.items():
        console.print(f"{key} : {old} → {value}")
    console.print(
        f"collecte {'active' if new.collect else 'en pause'}, "
        f"analyse {'active' if new.analyse else 'en pause'}, profil {new.profile}"
    )


@app.command("calibrate")
def calibrate_command() -> None:
    """Measure what this machine does with each stage (under ten minutes)."""
    from synoesis.flow.calibrate import calibrate

    found = calibrate(get_settings())
    table = Table("étape", "articles/min", "mémoire (Mo)", title="Calibration")
    for name, row in found["steps"].items():
        table.add_row(name, str(row["per_minute"]), str(row["mb"]))
    console.print(table)
    console.print(f"Profil proposé : {found['suggested']}")


@app.command("alert-test")
def alert_test() -> None:
    """Leave a test for the keeper: an alert must appear in the minute, collection or not."""
    (RUN / "alert-test").touch()
    console.print("demande déposée : l'alerte « essai » arrive dans la minute")


@app.command("supervise")
def supervise_command() -> None:
    """Start again the programs that no longer beat (scheduled task, every five minutes)."""
    from synoesis.core.logging import setup_logging
    from synoesis.supervisor import supervise

    os.environ.setdefault("SYNOESIS_LOG_FILE", str((LOGS / "supervisor.log").resolve()))
    setup_logging("INFO")
    for name, why in supervise(get_settings()):
        console.print(f"{name} relancé : {why}")


@app.command()
def supervisor(
    remove: bool = typer.Option(False, help="Take the scheduled task away"),
) -> None:
    """Install the scheduled task of Windows that keeps the platform running."""
    from synoesis import supervisor as task

    if sys.platform != "win32":
        raise typer.BadParameter("tâche planifiée Windows seulement ; ailleurs, voir le RUNBOOK")
    if remove:
        task.remove()
        console.print("superviseur retiré")
        return
    task.install(Path(sys.executable), Path.cwd())
    console.print("superviseur installé : à l'ouverture de session, puis toutes les 2 minutes")


# --- backups ------------------------------------------------------------------------------------


@app.command("restore-test")
def restore_test(dump: Path | None = typer.Option(None, help="Last one by default")) -> None:
    """Restore a backup in a temporary database, count its rows, drop it."""
    from synoesis.maintenance import test_restore

    result = test_restore(get_settings(), dump)
    console.print(result)
    if not result["ok"]:
        raise typer.Exit(1)


@app.command()
def clean() -> None:
    """Apply the disk limits: logs, traces, cached answers, old partial files."""
    from synoesis.maintenance import apply_caps

    console.print(apply_caps(get_settings()))


@app.command()
def journal() -> None:
    """Write one sample in var/journal.jsonl (the worker does it every five minutes)."""
    from synoesis.system import journal as write

    console.print(f"{datetime.now(UTC):%H:%M} {write(get_settings())['memory']}")


@app.command()
def soak(
    hours: float = typer.Option(24.0, min=0.01, help="Length of the endurance test"),
    every_s: float = typer.Option(60.0, min=1.0, help="Seconds between two looks"),
) -> None:
    """Endurance test: watch the running platform. It starts, stops and restarts nothing. The
    test ends at the first failure: the worker is gone, or its journal is silent for 15 minutes."""
    from synoesis.system import read_journal, soak_failure

    began = time.monotonic()
    failure = "" if _started("worker") else "le worker ne tourne pas : make up d'abord"
    while not failure and time.monotonic() - began < hours * 3600:
        time.sleep(min(every_s, max(0.0, hours * 3600 - (time.monotonic() - began))))
        elapsed = time.monotonic() - began
        failure = soak_failure(_started("worker") is not None, elapsed, read_journal(1.0))
    reached = (time.monotonic() - began) / 3600
    rows = read_journal(reached, points=10**6)
    down = sorted({n for r in rows for n, v in r["services"].items() if v != "ok"})
    console.print(f"{reached:.1f} h sur {hours:g}, {len(rows)} mesures")
    console.print(f"services tombés : {', '.join(down) or 'aucun'}")
    if rows:
        console.print(f"documents : {rows[0]['documents']} puis {rows[-1]['documents']}")
        console.print(f"mémoire résidente max : {max(r['memory']['total_mb'] for r in rows)} Mo")
    if failure:
        console.print(f"[red]arrêt : {failure}[/]")
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
