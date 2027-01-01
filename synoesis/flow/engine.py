"""The stages of the analysis, each with its queue, its batch and its switch.

A queue is never a list kept in memory: it is what the database says is not done yet. A stage
that stops, or a program that dies, starts again where it was, and an article that waits can
always be counted. Between two batches a stage reads its settings again: a change in the
application is in force within seconds."""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from filelock import Timeout
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.heavy import give_way, heavy_task
from synoesis.core.models import Document, LLMTask
from synoesis.core.resources import BACKLOG, FOLLOWED, FRESH, MACHINE, TIGHT_MB, Need, available_mb
from synoesis.flow.settings import FlowSettings, current
from synoesis.models.client import ModelsBusy

log = logging.getLogger(__name__)
STATE = Path("var/flow/state.json")
TURN_S = 60.0  # longest turn before the place is asked again
WARM_S = 240.0  # the models of a stage are still loaded after this
# Memory and cores of a stage before any calibration: model, batch and margin.
DEFAULT_MB = {"embed": 650, "entities": 700, "rules": 500, "translate": 1300}
CORES = {"embed": 2, "entities": 2, "rules": 2, "translate": 2}
GROUP = {"embed": "embed", "entities": "analysis", "rules": "analysis", "translate": "translate"}
Pick = Callable[[Session, int], list[Document]]


def rank_of(document: Document, now: datetime | None = None) -> int:
    """Class of an article in the order of work (see `core.resources`)."""
    from synoesis.enrich.pipeline import FRESH as RECENT

    moment = document.published_at or document.collected_at
    if (now or datetime.now(UTC)) - moment > RECENT:
        return BACKLOG
    return FOLLOWED if document.priority == 2 else FRESH


@dataclass
class Stage:
    name: str
    pick: Pick
    run: Callable[[list[uuid.UUID]], set[uuid.UUID]]  # returns the articles that failed
    idle_s: float = 5.0
    done: deque[tuple[float, int]] = field(default_factory=deque)
    warm_at: float = -1e9
    state: dict[str, Any] = field(default_factory=dict)
    failed: dict[uuid.UUID, int] = field(default_factory=dict)  # tries of those that fail

    def last_hour(self) -> int:
        since = time.time() - 3600
        while self.done and self.done[0][0] < since:
            self.done.popleft()
        return sum(n for _, n in self.done)


def closed(name: str, flow: FlowSettings, now: datetime) -> str:
    """Why a stage does not work now, in the words of the screen, or nothing."""
    if not flow.analyse:
        return "analyse en pause"
    if flow.steps.get(name) == "off":
        return "étape désactivée"
    if flow.steps.get(name) == "pause":
        return "étape en pause"
    if flow.paused(now):
        return "plage horaire de pause"
    if name == "translate" and flow.quiet(now):
        return "plage horaire discrète"
    return ""


def measured_mb(name: str) -> int:
    from synoesis.flow.capacity import last_calibration

    try:
        with session_scope() as session:
            row = last_calibration(session)
            found = (row.steps.get(name) or {}).get("mb") if row else None
    except Exception:
        found = None
    return max(200, int(found or DEFAULT_MB[name]))


class Engine:
    """One thread per stage. `core.resources` decides who computes."""

    def __init__(self, stages: list[Stage], stop: threading.Event) -> None:
        self.stages, self.stop = stages, stop

    def start(self) -> None:
        for stage in self.stages:
            threading.Thread(
                target=self.loop, args=(stage,), daemon=True, name=f"stage-{stage.name}"
            ).start()

    def loop(self, stage: Stage) -> None:
        while not self.stop.is_set():
            try:
                wait = self.turn(stage)
            except Timeout:
                continue  # asked to stop while waiting
            except ModelsBusy:  # nothing is counted against the articles
                stage.state = {"state": "attend", "reason": MACHINE}
                wait = 60.0
            except Exception as exc:
                log.exception("stage %s failed", stage.name)
                stage.state = {"state": "erreur", "reason": type(exc).__name__}
                wait = 30.0
            self.stop.wait(wait)

    def turn(self, stage: Stage) -> float:
        """One turn at the place. Returns the seconds to wait before the next one."""
        flow, now = current(), datetime.now()
        if why := closed(stage.name, flow, now):
            stage.state = {"state": "en pause", "reason": why}
            return 3.0
        target = flow.analyse_per_hour if stage.name == "rules" else None
        if target and stage.last_hour() >= target:
            stage.state = {"state": "attend", "reason": "débit cible atteint"}
            return 20.0
        size = flow.batch.get(stage.name, 8)
        first = self._next(stage, size)
        if not first:
            stage.state = {"state": "à jour", "reason": ""}
            return stage.idle_s
        mb = measured_mb(stage.name)
        warm = time.monotonic() - stage.warm_at < WARM_S
        need = Need(
            stage.name, GROUP[stage.name], mb, CORES[stage.name], rank_of(first[0]),
            0 if warm else mb,
        )  # fmt: skip

        def waits(reason: str) -> None:
            stage.state = {"state": "attend", "reason": reason}

        began = time.monotonic()
        with heavy_task(stage.name, need=need, on_wait=waits, stop=self.stop.is_set) as place:
            began = time.monotonic()
            ids = [d.id for d in first]
            while ids:
                stage.state = {"state": "travaille", "reason": ""}
                lost = stage.run(ids)
                n = len(ids) - len(lost)
                for doc_id in lost:
                    stage.failed[doc_id] = stage.failed.get(doc_id, 0) + 1
                stage.done.append((time.time(), n))
                place.documents += n
                stage.warm_at = time.monotonic()
                over = time.monotonic() - began > TURN_S or self.stop.is_set()
                if over or closed(stage.name, current(), datetime.now()):
                    break
                give_way()
                # A batch that changes nothing would come back for ever: it ends the turn.
                ids = [d.id for d in self._next(stage, size)] if n else []
        worked = time.monotonic() - began
        duty = current().duty(datetime.now())
        return min(180.0, worked * (1 / duty - 1)) if duty < 1 else 0.05

    @staticmethod
    def _next(stage: Stage, size: int) -> list[Document]:
        """Articles that failed three times step aside until the next start: they stay in the
        queue, counted as errors, and no longer hold the others back."""
        out = {i for i, tries in stage.failed.items() if tries >= 3}
        with session_scope() as session:
            return [d for d in stage.pick(session, size + len(out)) if d.id not in out][:size]


def lost(ids: list[uuid.UUID], errors: list[str]) -> set[uuid.UUID]:
    if any(ModelsBusy.__name__ in e for e in errors):
        raise ModelsBusy
    return {i for i in ids if any(e.startswith(str(i)) for e in errors)}


# --- the stages of the worker -------------------------------------------------------------------


def build_stages(settings: Settings) -> list[Stage]:
    """Services are made at the first batch: a worker at rest holds nothing."""
    from synoesis.enrich.pipeline import Enricher, EnrichStats, pending_entities, pending_rules
    from synoesis.flow.embed import EmbedStage, pending_embed

    embed = EmbedStage(settings)
    enrichers: dict[str, Enricher] = {}
    watched: dict[str, Any] = {}

    def enricher(name: str) -> Enricher:
        """One for each thread: it keeps entities of the session it works in."""
        from synoesis.enrich.runner import build_enrich_services

        if name not in enrichers:
            enrichers[name] = Enricher(build_enrich_services(settings))
        return enrichers[name]

    def entities(ids: list[uuid.UUID]) -> set[uuid.UUID]:
        from synoesis.enrich.runner import _entities_of

        stats, mine = EnrichStats(), enricher("entities")
        for doc_id in ids:
            _entities_of(mine, stats, doc_id)
            give_way()
        return lost(ids, stats.errors)

    def pick_rules(session: Session, limit: int) -> list[Document]:
        from synoesis.enrich.pipeline import pending_records

        return pending_records(session)[:limit] or pending_rules(session, limit)

    def embedded(ids: list[uuid.UUID]) -> set[uuid.UUID]:
        embed.run(ids, give_way)
        return set()

    def rules(ids: list[uuid.UUID]) -> set[uuid.UUID]:
        from synoesis.enrich.pipeline import CATEGORY
        from synoesis.enrich.priority import watchlists
        from synoesis.enrich.tasks import attach_document, rules_step

        mine, stats, failed = enricher("rules"), EnrichStats(), set[uuid.UUID]()
        if time.monotonic() - watched.get("at", -1e9) > 60:
            with session_scope() as session:
                rows = watchlists(session)
                for row in rows:
                    session.expunge(row)
                watched.update(at=time.monotonic(), rows=rows)
        with session_scope(readonly=True) as session:
            from synoesis.core.models import Source

            records = set(
                session.scalars(
                    select(Document.id)
                    .join(Source, Source.id == Document.source_id)
                    .where(Document.id.in_(ids), Source.kind.in_(CATEGORY))
                )
            )
        for doc_id in ids:
            try:
                if doc_id in records:
                    attach_document(mine, stats, doc_id, None)
                else:
                    rules_step(mine, stats, doc_id, watched["rows"])
            except ModelsBusy:
                raise
            except Exception:
                log.exception("rule extraction failed for %s", doc_id)
                failed.add(doc_id)
            give_way()
        return failed

    return [
        Stage("embed", pending_embed, embedded),
        Stage("entities", pending_entities, entities),
        Stage("rules", pick_rules, rules),
    ]


class TranslateLoop:
    """The translation works in a program of its own, which takes its place by itself."""

    def __init__(self, settings: Settings, stop: threading.Event) -> None:
        self.settings, self.stop = settings, stop
        self.state: dict[str, Any] = {}

    def start(self) -> None:
        threading.Thread(target=self.loop, daemon=True, name="stage-translate").start()

    def loop(self) -> None:
        from synoesis.enrich.runner import translate_apart

        while not self.stop.is_set():
            flow, now = current(), datetime.now()
            if why := closed("translate", flow, now):
                self.state = {"state": "en pause", "reason": why}
                self.stop.wait(3)
                continue
            try:
                with session_scope() as session:
                    waiting = park_languages(session, flow)
                if not waiting:
                    self.state = {"state": "à jour", "reason": ""}
                    self.stop.wait(30)
                    continue
                self.state = {"state": "travaille", "reason": ""}
                began = time.monotonic()
                alone = available_mb() < TIGHT_MB
                seconds = self.settings.translate_seconds / (2 if alone else 1)
                log.info("translate: %s", translate_apart(seconds))
                worked = time.monotonic() - began
                self.stop.wait(rest_s(worked, flow, now, alone))
            except Exception as exc:
                log.warning("translation failed: %s", type(exc).__name__)
                self.state = {"state": "erreur", "reason": type(exc).__name__}
                self.stop.wait(60)


def rest_s(worked: float, flow: FlowSettings, now: datetime, alone: bool) -> float:
    """Rest after a batch. When the stages take turns, the translation would fill every pause of
    the analysis and hold it for minutes: it then keeps to its share by itself."""
    part = flow.shares["translate"] / sum(flow.shares.values()) if alone else 1.0
    return max(20.0, min(1800.0 if alone else 300.0, worked * (1 / (flow.duty(now) * part) - 1)))


NOT_CHOSEN = "langue non choisie"


def park_languages(session: Session, flow: FlowSettings) -> int:
    """Headlines of the languages the user left out stay in the queue, with the reason. Returns
    those that can be translated now."""
    from sqlalchemy import cast, update
    from sqlalchemy.dialects.postgresql import UUID as PGUUID

    now = datetime.now(UTC)
    mine = LLMTask.kind == "translate", LLMTask.status == "pending"
    chosen = {c.split("-")[0] for c in flow.translate_languages}
    session.execute(
        update(LLMTask)
        .where(*mine, LLMTask.last_error == NOT_CHOSEN)
        .values(not_before=None, last_error=None)
    )
    if chosen:
        others = select(Document.id).where(
            func.split_part(func.coalesce(Document.language, ""), "-", 1).not_in(chosen)
        )
        session.execute(
            update(LLMTask)
            .where(*mine, cast(LLMTask.ref, PGUUID(as_uuid=True)).in_(others))
            .values(not_before=func.now() + func.make_interval(0, 0, 0, 1), last_error=NOT_CHOSEN)
            .execution_options(synchronize_session=False)
        )
    count = session.scalar(
        select(func.count())
        .select_from(LLMTask)
        .where(*mine, (LLMTask.not_before.is_(None)) | (LLMTask.not_before <= now))
    )
    return count or 0


def write_state(parts: dict[str, Any], path: Path = STATE) -> None:
    """What the worker does now, for the health page."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".draft")
    draft.write_text(
        json.dumps({"at": datetime.now(UTC).isoformat(), **parts}, ensure_ascii=False), "utf-8"
    )
    for _ in range(20):
        try:
            draft.replace(path)
            return
        except PermissionError:
            time.sleep(0.05)


def read_state(path: Path = STATE, fresh_s: float = 60) -> dict[str, Any] | None:
    try:
        found: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        age = datetime.now(UTC) - datetime.fromisoformat(found["at"])
        return found if age.total_seconds() < fresh_s else None
    except (OSError, ValueError, KeyError):
        return None
