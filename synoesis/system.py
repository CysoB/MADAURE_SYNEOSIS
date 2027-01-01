"""State of Synoesis itself: services, connectors, queues, memory, disk, backups. One sample
every five minutes in `var/journal.jsonl` gives the curves; the same sample raises the alerts."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psutil
from sqlalchemy import func, select, text

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import LLMModelState, Outbox, Source
from synoesis.freshness import late_families

VAR = Path("var")
JOURNAL = VAR / "journal.jsonl"
RESTORE = VAR / "backups" / "restore_test.json"
JOURNAL_LINES = 9000  # a month, one line every five minutes
PROGRAMS = {
    "synoesis.models.server": "modèles",
    "synoesis.api.main": "api",
    "synoesis.worker": "worker",
    "synoesis.keeper": "gardien",
    "next": "interface",
    "synoesis.cli mcp": "mcp",
    "synoesis.enrich.cli translate": "traduction",
    "synoesis.flow.calibrate": "calibration",
    "synoesis.": "tâche",
}
BOXES = [f"synoesis-{n}-1" for n in ("postgres", "redis", "minio", "weaviate")]
MEMORY_BUDGET_MB = 4096  # lines of the journal older than the settings
MIN_AVAILABLE_MB = 500
MAX_RESERVED_MB = 3000  # of one program: above, it leaks
MIN_DISK_GB = 10
LATE_BACKUP = timedelta(hours=48)
SOAK_SILENCE = timedelta(minutes=15)


def programs() -> tuple[dict[str, int], dict[str, int]]:
    """Memory of the Synoesis programs, in MB: resident, then reserved. Windows compresses what
    is reserved and unused, so a leak only shows in the second. Other programs are left alone."""
    resident: dict[str, int] = {}
    reserved: dict[str, int] = {}
    here = str(Path.cwd()).lower()
    for process in psutil.process_iter(["name", "cmdline"]):
        try:
            line = " ".join(process.info["cmdline"] or [])
            name = (process.info["name"] or "").lower()
            ours = "python" in name and "synoesis" in line
            front = "node" in name and "next" in line and here in (line + process.cwd()).lower()
            if not (ours or front):
                continue
            kind = next(v for k, v in PROGRAMS.items() if k in line)
            info = process.memory_info()
            resident[kind] = resident.get(kind, 0) + info.rss // 2**20
            private = int(getattr(info, "private", None) or info.rss) // 2**20
            reserved[kind] = reserved.get(kind, 0) + private
        except (psutil.Error, StopIteration, OSError):
            continue
    return resident, reserved


def containers() -> dict[str, int]:
    """Memory of the containers of this project only, in MB."""
    try:
        text_out = subprocess.run(
            # Named: the figures of every container of the machine took more than two minutes.
            ["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.MemUsage}}", *BOXES],
            capture_output=True, text=True, timeout=30, check=True,
        ).stdout  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return {}
    out = {}
    for line in text_out.splitlines():
        name, _, rest = line.partition(" ")
        if name.startswith("synoesis-"):
            amount = rest.split("/")[0].strip()
            number = float("".join(c for c in amount if c.isdigit() or c == "."))
            scale = 1024 if "GiB" in amount else 1 if "MiB" in amount else 1 / 1024
            out[name.removeprefix("synoesis-").removesuffix("-1")] = round(number * scale)
    return out


def memory() -> dict[str, Any]:
    from synoesis.flow import settings as flow

    (ours, reserved), boxes = programs(), containers()
    return {
        "programs": ours,
        "reserved": reserved,
        "containers": boxes,
        "total_mb": sum(ours.values()) + sum(boxes.values()),
        "reserved_mb": sum(reserved.values()) + sum(boxes.values()),
        "budget_mb": flow.current().memory_mb,  # each profile has its own
        "available_mb": psutil.virtual_memory().available // 2**20,
    }


def _folder_mb(folder: Path) -> int:
    return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()) // 2**20


def disk() -> dict[str, Any]:
    usage = shutil.disk_usage(Path.cwd())
    folders = {n: _folder_mb(VAR / n) for n in ("models", "backups", "logs", "traces")}
    return {"free_gb": round(usage.free / 1e9, 1), "folders_mb": folders}


def backups() -> dict[str, Any]:
    dumps = sorted((VAR / "backups").glob("*.dump"), key=lambda p: p.stat().st_mtime)
    last = dumps[-1] if dumps else None
    return {
        "count": len(dumps),
        "last": last.name if last else None,
        "last_at": datetime.fromtimestamp(last.stat().st_mtime, UTC).isoformat() if last else None,
        "last_mb": round(last.stat().st_size / 1e6, 1) if last else None,
        "restore_test": json.loads(RESTORE.read_text("utf-8")) if RESTORE.exists() else None,
    }


def _try(call: Callable[[], object]) -> str:
    try:
        call()
    except Exception as exc:
        return f"error: {type(exc).__name__}"
    return "ok"


STOPPED = "arrêté à la demande"


def _worker(call: Callable[[], object]) -> str:
    """Stopped by the user is a state, not a fault: nobody must be alarmed by it."""
    from synoesis.supervisor import wanted

    found = _try(call)
    return STOPPED if found != "ok" and "worker" not in wanted() else found


def _keeper() -> None:
    from synoesis.core import heartbeat

    silent = heartbeat.silent_for("keeper")
    if silent is None or silent > heartbeat.LATE:
        raise TimeoutError


def services(settings: Settings, api: bool = True) -> dict[str, str]:
    from synoesis.core.jobs import get_redis

    def http(url: str) -> Callable[[], object]:
        return lambda: httpx.get(url, timeout=3).raise_for_status()

    def postgres() -> None:
        with session_scope(readonly=True) as session:
            session.execute(text("SELECT 1"))

    scheme = "https" if settings.minio_secure else "http"
    weaviate = f"http://{settings.weaviate_host}:{settings.weaviate_http_port}"
    found = {
        "postgres": _try(postgres),
        "redis": _try(lambda: get_redis(settings.redis_url).ping()),
        "weaviate": _try(http(f"{weaviate}/v1/.well-known/ready")),
        "minio": _try(http(f"{scheme}://{settings.minio_endpoint}/minio/health/live")),
        "modèles": _try(http(f"{settings.model_service_url}/state")),
        "worker": _worker(http(f"http://127.0.0.1:{settings.worker_metrics_port}/metrics")),
        "gardien": _try(_keeper),
    }
    if api:
        found["api"] = _try(
            http(f"{settings.api_base_url.replace('localhost', '127.0.0.1')}/health")
        )
    return found


# Failures since the last success, of the sources that are still collected.
FAILING = """
select r.source_id, count(*) as failures, max(s.last_error)
from ingest_runs r join sources s on s.id = r.source_id
where s.status in ('probation', 'active', 'degraded') and r.status = 'failed'
  and r.started_at > coalesce(
    (select max(o.started_at) from ingest_runs o
     where o.source_id = r.source_id and o.status = 'success'), '-infinity')
group by 1 having count(*) >= 3 order by 2 desc limit 30
"""


def connectors() -> dict[str, Any]:
    with session_scope(readonly=True) as session:
        states = {
            str(status): count
            for status, count in session.execute(
                select(Source.status, func.count()).group_by(Source.status)
            ).tuples()
        }
        failing = [
            {"id": r[0], "failures": r[1], "error": (r[2] or "")[:120]}
            for r in session.execute(text(FAILING))
        ]
    return {"states": states, "failing": failing}


def queues() -> dict[str, Any]:
    from synoesis.core.heavy import running
    from synoesis.llm.queue import queue_state

    with session_scope(readonly=True) as session:
        waiting: dict[str, int] = {}
        for line in queue_state(session):
            waiting[line["kind"]] = waiting.get(line["kind"], 0) + line["pending"]
        outbox = session.scalar(
            select(func.count()).select_from(Outbox).where(Outbox.processed_at.is_(None))
        )
    return {"llm": waiting, "index": outbox or 0, "heavy": running()}


def quota() -> dict[str, Any]:
    """Share of the daily requests left, per provider and model, as the services said it."""
    now = datetime.now(UTC)
    from synoesis.llm.quota import ModelState

    with session_scope(readonly=True) as session:
        rows = session.scalars(select(LLMModelState).where(LLMModelState.available)).all()
        return {
            f"{r.provider}/{r.model}": {
                "left": ModelState(
                    **{f: getattr(r, f) for f in ModelState.__dataclass_fields__}
                ).requests_left(now),
                "limit": r.limit_requests,
                "paused": bool(r.paused_until and r.paused_until > now),
            }
            for r in rows
        }


def state(settings: Settings, api: bool = True) -> dict[str, Any]:
    from concurrent.futures import ThreadPoolExecutor

    parts: dict[str, Callable[[], Any]] = {
        "services": lambda: services(settings, api), "connectors": connectors, "queues": queues,
        "quota": quota, "memory": memory, "disk": disk, "backups": backups,
        "late": lambda: late_families(settings),
    }  # fmt: skip
    with ThreadPoolExecutor(len(parts)) as pool:
        found = {name: pool.submit(call) for name, call in parts.items()}
    out: dict[str, Any] = {"at": datetime.now(UTC).isoformat()}
    for name, future in found.items():
        out[name] = {} if future.exception() else future.result()
    return out


# --- journal and alerts -------------------------------------------------------------------------


def _search_ms(settings: Settings) -> int | None:
    """One real search through the API, when it runs."""
    url = settings.api_base_url.replace("localhost", "127.0.0.1")
    try:
        start = time.monotonic()
        httpx.get(
            f"{url}/search/passages", params={"q": "sécurité au Sahel"}, timeout=30
        ).raise_for_status()
        return round((time.monotonic() - start) * 1000)
    except httpx.HTTPError:
        return None


def flow_sample(session: Any) -> dict[str, Any]:
    from synoesis.flow.health import sample as measured
    from synoesis.flow.settings import current

    flow = current()
    return {**measured(session), "collect": flow.collect, "analyse": flow.analyse}


def sample(settings: Settings) -> dict[str, Any]:
    now = state(settings)
    since = datetime.now(UTC) - timedelta(minutes=5)
    with session_scope(readonly=True) as session:
        runs = session.execute(
            text(
                "select count(*), count(*) filter (where status = 'failed') "
                "from ingest_runs where started_at >= :since"
            ),
            {"since": since},
        ).one()
        documents = session.scalar(text("select count(*) from documents"))
        flow = flow_sample(session)
    return {
        **now, "flow": flow, "search_ms": _search_ms(settings),
        "runs": runs[0], "failed_runs": runs[1],
        "documents": documents,
    }  # fmt: skip


def journal(settings: Settings, path: Path = JOURNAL) -> dict[str, Any]:
    line = sample(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(line, ensure_ascii=False) + "\n")
    if path.stat().st_size > 40_000_000:
        with path.open(encoding="utf-8") as lines:
            kept = deque(lines, maxlen=JOURNAL_LINES)
        path.write_text("".join(kept), encoding="utf-8")
    raise_alerts(settings, line)
    watch_backlog(settings)
    return line


def watch_backlog(settings: Settings) -> int | None:
    """Queue that grows for more than an hour: said with the setting that would help most."""
    from synoesis.alerts.system import raise_alert
    from synoesis.flow.capacity import last_calibration
    from synoesis.flow.health import advise, growing, recent_turns, waits
    from synoesis.flow.settings import current

    flow = current()
    if not (flow.collect or flow.analyse):
        return None
    more = growing(read_journal(1.3), datetime.now(UTC))
    if more is None:
        return None
    with session_scope() as session:
        row = last_calibration(session)
        advice = advise(
            flow, waits(recent_turns()), row.machine if row else {}, datetime.now()
        )["sentence"]  # fmt: skip
        raise_alert(
            session, settings, "backlog", f"file d'analyse : {more} articles de plus en une heure",
            f"Réglage le plus utile : {advice} Rien n'est changé sans vous.", "warning", "growing",
            "admin",
        )  # fmt: skip
    return more


def read_journal(hours: float, points: int = 300, path: Path = JOURNAL) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
    with path.open(encoding="utf-8") as lines:
        rows = [r for line in lines if line.strip() and (r := json.loads(line))["at"] >= since]
    step = max(1, len(rows) // points)
    return rows[::step]


def soak_failure(
    worker: bool, elapsed_s: float, rows: list[dict[str, Any]], now: datetime | None = None
) -> str:
    """Why an endurance test ends early, or nothing."""
    if not worker:
        return "le worker s'est arrêté"
    now = now or datetime.now(UTC)
    last = datetime.fromisoformat(rows[-1]["at"]) if rows else None
    silent = last is None or now - last > SOAK_SILENCE
    return "journal muet depuis 15 minutes" if silent and elapsed_s > 900 else ""


def problems(line: dict[str, Any], now: datetime | None = None) -> list[tuple[str, str, str]]:
    """(rule, subject, sentence) of what needs attention. Names only, never a content."""
    now = now or datetime.now(UTC)
    out = [
        ("service", name, f"service arrêté : {name}")
        for name, found in line.get("services", {}).items()
        if found not in ("ok", STOPPED)
    ]
    out += [
        ("connector", c["id"], f"source en panne : {c['id']} ({c['failures']} échecs de suite)")
        for c in line.get("connectors", {}).get("failing", [])
        if c["failures"] >= 5
    ]
    providers: dict[str, list[bool]] = {}
    for name, q in line.get("quota", {}).items():
        spent = q["paused"] or (q["left"] is not None and q["left"] < 1)
        providers.setdefault(name.split("/")[0], []).append(spent)
    out += [
        ("quota", p, f"quota épuisé chez {p} : les tâches de fond attendent")
        for p, spent in providers.items()
        if all(spent)
    ]
    out += [
        (
            "freshness", f["family"],
            f"collecte en retard : {f['family']}, {f['median_min']:.0f} min pour un objectif de "
            f"{f['target_min']} min",
        )
        for f in line.get("late") or []
        if line.get("flow", {}).get("collect", True)  # paused by the user: late on purpose
    ]  # fmt: skip
    used = line.get("memory", {})
    if used.get("total_mb", 0) > used.get("budget_mb", MEMORY_BUDGET_MB):
        out.append(("memory", "budget", f"mémoire : {used['total_mb']} Mo, budget dépassé"))
    out += [
        ("memory", name, f"mémoire : {name} réserve {mb} Mo, à redémarrer")
        for name, mb in used.get("reserved", {}).items()
        if mb > MAX_RESERVED_MB
    ]
    if used.get("available_mb", MIN_AVAILABLE_MB) < MIN_AVAILABLE_MB:
        out.append(("memory", "machine", "mémoire de la machine presque pleine"))
    if (free := line.get("disk", {}).get("free_gb")) is not None and free < MIN_DISK_GB:
        out.append(("disk", "free", f"disque presque plein : {free} Go libres"))
    last = line.get("backups", {}).get("last_at")
    if line.get("backups") and (last is None or now - datetime.fromisoformat(last) > LATE_BACKUP):
        out.append(("backup", "late", "aucune sauvegarde depuis plus de deux jours"))
    return out


def raise_alerts(settings: Settings, line: dict[str, Any]) -> int:
    from synoesis.alerts.system import raise_alert

    raised = 0
    with session_scope() as session:
        for rule, key, sentence in problems(line):
            severity = "critical" if rule in ("service", "disk") else "warning"
            raised += (
                raise_alert(session, settings, rule, sentence, severity=severity, key=key)  # type: ignore[arg-type]
                is not None
            )
    return raised
