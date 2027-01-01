"""The health of the ingestion: for each stage its queue, what goes in and out, what it waits for,
and the one setting that would help most when the backlog grows."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from synoesis.core.config import get_settings
from synoesis.core.models import Document, Entity, LLMTask
from synoesis.core.resources import ALONE, MACHINE, SHARE, TOKENS, URGENT
from synoesis.core.resources import CORES as CORE_WAIT
from synoesis.flow.capacity import last_calibration, waiting_now
from synoesis.flow.engine import closed, read_state
from synoesis.flow.settings import GROUPS, FlowSettings
from synoesis.flow.sources import METADATA

HEAVY = Path("var/heavy.jsonl")
GROWING = timedelta(hours=1)
_OUT = text("""
select step, count(*) from processing_steps
where done_at > now() - interval '1 hour' and step in ('entities', 'claims') group by 1
""")


def recent_turns(hours: float = 1, path: Path = HEAVY) -> list[dict[str, Any]]:
    since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat("T", "seconds")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-3000:]
    except OSError:
        return []
    rows = (json.loads(line) for line in lines if line.strip())
    return [r for r in rows if r["ended_at"] >= since and "group" in r]


def shares(turns: list[dict[str, Any]], flow: FlowSettings) -> list[dict[str, Any]]:
    """Real share of the computing time of each group, against the one set."""
    worked = dict.fromkeys(GROUPS, 0.0)
    for turn in turns:
        worked[turn["group"]] = worked.get(turn["group"], 0.0) + turn["seconds"]
    total, asked = sum(worked.values()), sum(flow.shares.values())
    return [
        {
            "group": g, "set": round(100 * flow.shares[g] / asked),
            "real": round(100 * worked[g] / total) if total else None,
            "seconds": round(worked[g]),
        }
        for g in GROUPS
    ]  # fmt: skip


def waits(turns: list[dict[str, Any]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for turn in turns:
        for reason, seconds in (turn.get("waits") or {}).items():
            out[reason] = round(out.get(reason, 0.0) + seconds, 1)
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def advise(
    flow: FlowSettings, seen: dict[str, float], machine: dict[str, Any], now: datetime
) -> dict[str, Any]:
    """The most useful setting when the analysis does not follow. One only, never applied."""

    def say(setting: str, value: Any, sentence: str) -> dict[str, Any]:
        return {"setting": setting, "value": value, "sentence": sentence}

    if not flow.analyse:
        return say("analyse", True, "Relancer l'analyse, en pause.")
    for step, name in (("embed", "vecteurs"), ("entities", "entités"), ("rules", "affirmations")):
        if flow.steps[step] != "on":
            return say(f"steps.{step}", "on", f"Relancer l'étape « {name} », arrêtée.")
    if flow.paused(now):
        return say("hours.enabled", False, "Lever la plage horaire de pause.")
    top = next(iter(seen), "")
    enough = sum(seen.values()) > 300
    free = int(machine.get("memory_mb", 0) * 0.75) - flow.memory_mb
    if enough and top == TOKENS and free >= 512:
        return say("memory_mb", flow.memory_mb + min(free, 1024), "Augmenter la mémoire accordée.")
    if enough and top in (MACHINE, ALONE):
        if flow.translate_scope != "titres":
            return say(
                "translate_scope", "titres",
                "La mémoire de la machine manque : ne traduire que les titres, et fermer les "
                "programmes inutiles.",
            )  # fmt: skip
        return say("machine", None, "La mémoire de la machine manque : fermer des programmes.")
    if enough and top == CORE_WAIT and flow.cores < machine.get("cores", 1):
        return say("cores", flow.cores + 1, "Accorder un cœur de plus.")
    if flow.duty(now) < 0.95:
        if flow.quiet(now):
            return say("hours.enabled", False, "Lever la plage horaire discrète.")
        return say("intensity", 100, "Pousser le curseur à « maximal ».")
    if enough and top in (SHARE, URGENT) and flow.analysis_min < 70:
        return say("analysis_min", min(90, flow.analysis_min + 15), "Garantir plus à l'analyse.")
    return say(
        "sources",
        "métadonnées",
        "Passer les sources de basse priorité en « métadonnées seulement », ou les espacer.",
    )


def growing(samples: list[dict[str, Any]], now: datetime) -> int | None:
    """Articles more than an hour ago, when the queue has grown over the whole hour."""
    points = [
        (datetime.fromisoformat(s["at"]), s["flow"]["waiting"])
        for s in samples
        if (s.get("flow") or {}).get("waiting") is not None
    ]
    hour = [(t, n) for t, n in points if now - t <= GROWING + timedelta(minutes=10)]
    if len(hour) < 6 or now - hour[0][0] < GROWING:
        return None
    first, last = hour[0][1], hour[-1][1]
    middle = hour[len(hour) // 2][1]
    return last - first if last > middle > first and last - first >= max(20, first * 0.05) else None


def sample(session: Session) -> dict[str, Any]:
    """One line of the journal, every five minutes."""
    hour = datetime.now(UTC) - timedelta(hours=1)
    analysed: dict[str, int] = dict(session.execute(_OUT).all())
    return {
        "waiting": waiting_now(session),
        "collected_hour": session.scalar(
            select(func.count()).select_from(Document).where(Document.collected_at > hour)
        ),
        "analysed_hour": analysed.get("claims", 0),
    }


NO_CONTACT = (
    "Wikidata demande une adresse de contact : renseigner CONTACT_EMAIL dans .env, puis relancer. "
    "La liaison reprend seule."
)


def _wikidata(
    session: Session, flow: FlowSettings, now: datetime, hour: datetime
) -> dict[str, Any]:
    from synoesis.enrich.link_queue import TRIED, to_link

    settings = get_settings()
    waiting = session.scalar(select(func.count()).select_from(to_link().subquery())) or 0
    done = session.scalar(
        select(func.count())
        .select_from(Entity)
        .where(Entity.meta[TRIED].astext > hour.isoformat("T", "seconds"))
    )
    why = (
        "désactivée (WIKIDATA_ENABLED)" if not settings.wikidata_enabled
        else NO_CONTACT if not settings.contact
        else closed("entities", flow, now)
    )  # fmt: skip
    return {
        "name": "wikidata", "label": "Liaison Wikidata", "waiting": waiting, "in_hour": None,
        "out_hour": done, "failed": 0, "reason": why,
        "state": "en pause" if why else "attend" if waiting else "à jour",
    }  # fmt: skip


def health(session: Session, flow: FlowSettings) -> dict[str, Any]:
    from synoesis.enrich.pipeline import waiting
    from synoesis.flow.embed import to_embed

    now = datetime.now()
    hour = datetime.now(UTC) - timedelta(hours=1)
    state = read_state()
    turns = recent_turns()
    queue = waiting(session)
    out_of: dict[str, int] = dict(session.execute(_OUT).all())
    embedded = sum(t.get("documents") or 0 for t in turns if t["task"] == "embed")
    arrived = session.scalar(
        select(func.count()).select_from(Document).where(Document.collected_at > hour)
    )
    fresh = session.scalar(
        select(func.count())
        .select_from(Document)
        .where(
            Document.collected_at > hour,
            Document.duplicate_of.is_(None),
            Document.hold.is_(None),
        )
    )
    tasks: dict[str, int] = {}
    for kind, count in session.execute(
        select(LLMTask.kind, func.count()).where(LLMTask.status == "pending").group_by(LLMTask.kind)
    ):
        tasks[kind] = count
    finished = dict(
        session.execute(
            select(LLMTask.kind, func.count())
            .where(LLMTask.status == "done", LLMTask.finished_at > hour)
            .group_by(LLMTask.kind)
        ).all()
    )
    created = dict(
        session.execute(
            select(LLMTask.kind, func.count())
            .where(LLMTask.created_at > hour)
            .group_by(LLMTask.kind)
        ).all()
    )
    due = session.scalar(
        select(func.count()).select_from(Document).where(Document.recheck_at <= func.now())
    )
    held = session.scalar(
        select(func.count()).select_from(Document).where(Document.hold == METADATA)
    )
    first = session.scalar(select(func.count()).select_from(to_embed().subquery())) or 0
    live = (state or {}).get("stages", {})
    visits = (state or {}).get("collect") or {}

    def stage(
        name: str, label: str, waiting: int | None, arriving: int | None, done: int | None
    ) -> dict[str, Any]:  # fmt: skip
        why = closed(name, flow, now)
        seen = live.get(name) or {}
        return {
            "name": name, "label": label, "waiting": waiting, "in_hour": arriving,
            "out_hour": done, "failed": seen.get("failed", 0),
            "state": "en pause" if why else seen.get("state") or "arrêté",
            "reason": why or seen.get("reason") or ("" if state else "worker arrêté"),
        }  # fmt: skip

    stages = [
        {
            "name": "collect", "label": "Récupération et dédoublonnage", "waiting": None,
            "in_hour": arrived, "out_hour": arrived, "failed": 0,
            "state": visits.get("state", "arrêté") if flow.collect else "en pause",
            "reason": (
                visits.get("reason", "worker arrêté") if flow.collect else "collecte en pause"
            ),
        },
        stage("embed", "Vecteurs et index", first, fresh, embedded),
        stage("entities", "Entités", queue["entities"], embedded, out_of.get("entities", 0)),
        stage("rules", "Affirmations par règles", queue["rules"], out_of.get("entities", 0),
              out_of.get("claims", 0)),
        stage("llm", "Lecture par modèle de langue", tasks.get("claims", 0),
              created.get("claims", 0), finished.get("claims", 0)),
        stage("translate", "Traduction", tasks.get("translate", 0), created.get("translate", 0),
              finished.get("translate", 0)),
        stage("recheck", "Revérification", due, None, None),
        _wikidata(session, flow, now, hour),
    ]  # fmt: skip
    backlog = first + queue["entities"] + queue["rules"]
    analysed = out_of.get("claims", 0)
    gain = analysed - (fresh or 0)
    found, late = waits(turns), backlog > 0 and gain <= 0
    row = last_calibration(session)
    return {
        "stages": stages, "backlog": backlog, "held": held, "collected_hour": arrived,
        "to_analyse_hour": fresh, "analysed_hour": analysed,
        "hours_to_clear": 0.0 if not backlog else round(backlog / gain, 1) if gain > 0 else None,
        "shares": shares(turns, flow), "waits": found,
        "collect": visits,
        "advice": advise(flow, found, row.machine if row else {}, now) if late else None,
    }  # fmt: skip
