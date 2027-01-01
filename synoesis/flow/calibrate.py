"""Calibration: what this machine does with the sample shipped with the application.

The real stages run on sixteen invented articles, in a transaction that is taken back at the end.
Nothing else computes meanwhile. It lasts a few minutes; the result is dated and kept."""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psutil

from synoesis.core.config import Settings
from synoesis.core.db import rehearsal, session_scope
from synoesis.core.heavy import heavy_task
from synoesis.core.models import Calibration, Source
from synoesis.core.resources import FOLLOWED, Need
from synoesis.flow.capacity import _base, budget
from synoesis.flow.machine import detect, suggest

log = logging.getLogger(__name__)
SAMPLE = Path(__file__).with_name("sample.json")
PROGRESS = Path("var/flow/calibration.json")
WARM = 2  # articles read first, untimed: loading a model is not its speed
LIMIT_S = 600


@dataclass
class Measure:
    seconds: float = 0.0
    mb: int = 0


class Meter:
    """Memory of this program and of the model service, from before the step to its peak."""

    def __init__(self, settings: Settings) -> None:
        self.url = settings.model_service_url
        self.mine = psutil.Process()

    def free(self) -> None:
        httpx.post(f"{self.url}/free", timeout=60)

    def now(self) -> int:
        service = httpx.get(f"{self.url}/state", timeout=30).json()["memory_mb"]
        return int(service + self.mine.memory_info().rss / 1e6)

    @contextmanager
    def watch(self, measure: Measure) -> Iterator[None]:
        start, stop = self.now(), threading.Event()
        peak = [start]

        def look() -> None:
            while not stop.wait(0.3):
                try:
                    peak[0] = max(peak[0], self.now())
                except httpx.HTTPError:
                    continue

        thread = threading.Thread(target=look, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(35)
            measure.mb = max(0, peak[0] - start)


def _tell(step: str, done: int, total: int, error: str = "") -> None:
    PROGRESS.parent.mkdir(parents=True, exist_ok=True)
    at = datetime.now(UTC).isoformat()
    PROGRESS.write_text(
        json.dumps({"at": at, "step": step, "done": done, "total": total, "error": error}), "utf-8"
    )


def _insert(settings: Settings, articles: list[dict[str, str]]) -> list[uuid.UUID]:
    """The sample goes through the real first stage, as if a feed had just brought it."""
    from synoesis.ingest.core.models import RawItem, SourceConfig
    from synoesis.processing.dedup import DedupIndex
    from synoesis.processing.embeddings import embedder_from_settings
    from synoesis.processing.injection import RegexDetector
    from synoesis.processing.pipeline import Processor

    name = f"calibration-{uuid.uuid4().hex[:8]}"
    config = {
        "id": name, "kind": "rss", "language": "fr", "url": "https://calibration.invalid/rss",
        "schedule": "0 * * * *", "source_kind": "média", "license": "sample", "name": name,
    }  # fmt: skip
    items = [
        RawItem(
            source_id=name, channel="rss", url=f"https://calibration.invalid/{name}/{i}",
            title=a["title"], summary=a["text"], language=a["language"],
            published_at=datetime.now(UTC), raw_ref=f"calibration/{i}", sha256=f"{i:064x}",
            content_policy="metadata_only",
        )
        for i, a in enumerate(articles)
    ]  # fmt: skip
    with session_scope() as session:
        session.add(
            Source(
                id=name,
                name=name,
                kind="rss",
                status="active",
                config=config,
                schedule=config["schedule"],
                language="fr",
            )
        )
        session.flush()
        processor = Processor(
            embedder_from_settings(settings), RegexDetector(), DedupIndex(), defer=True
        )
        processor.process(session, items, SourceConfig.model_validate(config))
        from sqlalchemy import select

        from synoesis.core.models import Document

        rows = session.execute(
            select(Document.id, Document.url).where(Document.source_id == name)
        ).tuples()
        order = {url: doc_id for doc_id, url in rows}
    return [order[i.url] for i in items if i.url in order]


def _steps(
    settings: Settings, ids: list[uuid.UUID], articles: list[dict[str, str]]
) -> dict[str, tuple[int, Callable[[], None], Callable[[], None]]]:
    """stage -> (articles timed, warm-up, work)."""
    from synoesis.enrich.pipeline import Enricher, EnrichStats
    from synoesis.enrich.runner import _entities_of, build_enrich_services
    from synoesis.enrich.tasks import rules_step
    from synoesis.flow.embed import EmbedStage

    embed, stats = EmbedStage(settings), EnrichStats()
    made: list[Enricher] = []

    def enricher() -> Enricher:
        if not made:
            made.append(Enricher(build_enrich_services(settings)))
        return made[0]

    def entities(chosen: list[uuid.UUID]) -> None:
        for doc_id in chosen:
            _entities_of(enricher(), stats, doc_id)
        if stats.errors:
            raise RuntimeError(stats.errors[0].split(": ")[1])

    def rules(chosen: list[uuid.UUID]) -> None:
        for doc_id in chosen:
            rules_step(enricher(), stats, doc_id, [])

    first, rest = ids[:WARM], ids[WARM:]
    return {
        "embed": (len(rest), lambda: _drop(embed.run(first)), lambda: _drop(embed.run(rest))),
        "entities": (len(rest), lambda: entities(first), lambda: entities(rest)),
        "rules": (len(rest), lambda: rules(first), lambda: rules(rest)),
        "translate": (
            sum(a["language"] != "fr" for a in articles), lambda: None,
            lambda: _translate(settings, articles),
        ),
    }  # fmt: skip


def _drop(_: object) -> None: ...


def _translate(settings: Settings, articles: list[dict[str, str]]) -> None:
    """Title and first sentences, language by language, the models loaded as in real work."""
    from synoesis.processing.embeddings import embedder_from_settings
    from synoesis.processing.translation import TranslationService

    service = TranslationService(settings, embedder=embedder_from_settings(settings))
    try:
        for language in sorted({a["language"] for a in articles} - {"fr"}):
            mine = [a for a in articles if a["language"] == language]
            texts = [t for a in mine for t in (a["title"], a["text"])]
            with session_scope() as session:
                service.translate(session, texts, language, "fr")
    finally:
        service.close()


def calibrate(settings: Settings) -> dict[str, Any]:
    """Measures each stage, writes the result, returns it."""
    articles = json.loads(SAMPLE.read_text(encoding="utf-8"))["articles"]
    room = budget()
    machine = detect()
    out: dict[str, dict[str, Any]] = {}
    _tell("attente", 0, 4)
    # Everything for itself: a stage working beside would be measured with it.
    need = Need("calibration", "other", room.mb, room.cores, FOLLOWED, 0)
    with heavy_task("calibration", need=need):
        meter, began = Meter(settings), time.monotonic()
        meter.free()
        time.sleep(2)
        machine["base_mb"] = rest_mb()
        with rehearsal():
            ids = _insert(settings, articles)
            if len(ids) < len(articles) - 2:
                raise RuntimeError("sample not stored")
            for number, (name, (count, warm, work)) in enumerate(
                _steps(settings, ids, articles).items()
            ):
                _tell(name, number, 4)
                measure = Measure()
                with meter.watch(measure):
                    warm()
                    start = time.monotonic()
                    work()
                    measure.seconds = time.monotonic() - start
                out[name] = {
                    "per_minute": round(count * 60 / max(0.01, measure.seconds), 1),
                    "mb": measure.mb, "articles": count, "seconds": round(measure.seconds, 1),
                }  # fmt: skip
                if name != "entities":  # the rules ask the same family of models
                    meter.free()
                if time.monotonic() - began > LIMIT_S:
                    raise TimeoutError("calibration over ten minutes")
    a = 1 / (1 / out["entities"]["per_minute"] + 1 / out["rules"]["per_minute"])
    profile = suggest(machine, a * 60)
    with session_scope() as session:
        machine["suggested"] = profile
        row = Calibration(machine=machine, steps=out, seconds=round(time.monotonic() - began, 1))
        session.add(row)
        session.flush()
        at = row.at
    _base.clear()
    _tell("terminée", 4, 4)
    return {
        "machine": machine, "steps": out, "suggested": profile, "at": at.isoformat(),
        "analysed_per_hour": round(a * 60),
    }  # fmt: skip


def rest_mb() -> int:
    """Platform at rest: programs started here, without models, and the data containers."""
    from synoesis.system import memory

    found = memory()
    asleep = {k: v for k, v in found["programs"].items() if k not in ("tâche", "calibration")}
    return int(sum(asleep.values()) + sum(found["containers"].values()))


def progress() -> dict[str, Any] | None:
    try:
        found: dict[str, Any] = json.loads(PROGRESS.read_text(encoding="utf-8"))
        return found
    except (OSError, ValueError):
        return None


def main() -> None:
    from synoesis.core.config import get_settings
    from synoesis.core.logging import setup_logging

    settings = get_settings()
    setup_logging(settings.log_level)
    try:
        print(json.dumps(calibrate(settings), ensure_ascii=False))
    except Exception as exc:
        _tell("échec", 0, 4, type(exc).__name__)
        raise


if __name__ == "__main__":
    main()
