"""One-off maintenance operations, each guarded by a recent database backup."""

from __future__ import annotations

import html
import json
import logging
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import CursorResult, delete, func, select, text, update
from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.models import (
    Chunk,
    Claim,
    Contradiction,
    Event,
    EventUpdate,
    LLMCache,
    LLMUsage,
    Outbox,
    ProcessingStep,
    Relation,
)
from synoesis.processing.normalize import ENTITY

log = logging.getLogger(__name__)

BACKUP_DIR = Path("var/backups")
BACKUP_MAX_AGE_S = 6 * 3600


AUTO_PREFIX = "synoesis-auto-"


def dump_database(
    settings: Settings, directory: Path = BACKUP_DIR, prefix: str = AUTO_PREFIX
) -> Path:
    """pg_dump of the project database through its container. The file only takes its final
    name once complete, then the oldest automatic dumps go; manual ones are never touched."""
    from sqlalchemy.engine import make_url

    url = make_url(settings.database_url)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{prefix}{datetime.now(UTC):%Y%m%d-%H%M%S}.dump"
    partial = target.with_suffix(".partial")
    command = [
        "docker", "compose", "exec", "-T", "postgres",
        "pg_dump", "-U", str(url.username), "-d", str(url.database), "-Fc", "-Z", "6",
    ]  # fmt: skip
    try:
        with partial.open("wb") as out:
            subprocess.run(command, stdout=out, check=True, timeout=900)
        with partial.open("rb") as head:
            if head.read(5) != b"PGDMP":
                raise RuntimeError("pg_dump produced no archive")
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    rotate(directory, settings.backup_keep)
    return target


def newest_automatic(directory: Path = BACKUP_DIR) -> Path | None:
    return max(directory.glob(f"{AUTO_PREFIX}*.dump"), default=None)


RESTORED = "synoesis_restore_test"


def test_restore(settings: Settings, dump: Path | None = None) -> dict[str, Any]:
    """A backup is only worth what it gives back: restore it beside the real database, compare
    the number of rows of each table, drop the copy. The real database is only read."""
    from sqlalchemy.engine import make_url

    dumps = sorted(BACKUP_DIR.glob("*.dump"), key=lambda p: p.stat().st_mtime)
    if dump is None and not dumps:
        raise BackupMissingError("no backup in var/backups/")
    source = dump or dumps[-1]
    url = make_url(settings.database_url)
    user, name = str(url.username), str(url.database)
    base = ["docker", "compose", "exec", "-T", "postgres"]

    def sql(database: str, query: str) -> str:
        command = [
            *base,
            "psql",
            "-U",
            user,
            "-d",
            database,
            "-v",
            "ON_ERROR_STOP=1",
            "-Atc",
            query,
        ]
        return subprocess.run(
            command, capture_output=True, text=True, check=True, timeout=300
        ).stdout

    counts = (
        "select table_name, (xpath('/row/c/text()', query_to_xml(format('select count(*) as c "
        "from %I', table_name), false, true, '')))[1]::text from information_schema.tables "
        "where table_schema = 'public' and table_type = 'BASE TABLE' order by 1"
    )
    start = time.monotonic()
    sql(name, f"drop database if exists {RESTORED}")
    sql(name, f"create database {RESTORED}")
    try:
        with source.open("rb") as data:
            done = subprocess.run(
                [*base, "pg_restore", "-U", user, "-d", RESTORED, "--no-owner"],
                stdin=data, capture_output=True, timeout=900,
            )  # fmt: skip
        found = dict(r.split("|") for r in sql(RESTORED, counts).split())
        live = dict(r.split("|") for r in sql(name, counts).split())
    finally:
        sql(name, f"drop database if exists {RESTORED}")
    result = {
        "ok": done.returncode == 0 and set(found) == set(live) and int(found["documents"]) > 0,
        "dump": source.name, "at": datetime.now(UTC).isoformat(),
        "seconds": round(time.monotonic() - start), "tables": len(found),
        "rows": sum(map(int, found.values())), "rows_live": sum(map(int, live.values())),
        "documents": int(found["documents"]), "missing": sorted(set(live) - set(found)),
    }  # fmt: skip
    (BACKUP_DIR / "restore_test.json").write_text(json.dumps(result), encoding="utf-8")
    return result


CACHE_ROWS = 20_000
MODELS_MAX_MB = 6_000


def apply_caps(settings: Settings) -> dict[str, Any]:
    """Disk limits. Positions of aircraft and ships have their own (48 h, 200 000 rows). Local
    models are only measured: deleting one would stop the program that uses it."""
    from synoesis.core.db import session_scope

    var = Path("var")
    removed = 0
    # A partial backup of the last hour is being written.
    cut = [p for p in var.glob("backups/*.partial") if time.time() - p.stat().st_mtime > 3600]
    # Signs left by programs that were cut while they waited for their turn.
    dead = [p for p in var.glob("heavy.wait/*") if time.time() - p.stat().st_mtime > 3600]
    for old in [*var.glob("logs/*.log.[5-9]"), *cut, *dead]:
        try:
            old.unlink(missing_ok=True)
            removed += 1
        except PermissionError:  # still open somewhere: next day
            continue
    with session_scope() as session:
        keep = session.scalars(
            select(LLMCache.created_at)
            .order_by(LLMCache.created_at.desc())
            .offset(CACHE_ROWS)
            .limit(1)
        ).first()
        cached = (
            _deleted(session, delete(LLMCache).where(LLMCache.created_at <= keep)) if keep else 0
        )
        done = _deleted(
            session,
            delete(Outbox).where(Outbox.processed_at < datetime.now(UTC) - timedelta(days=7)),
        )
    size = sum(f.stat().st_size for f in (var / "models").rglob("*") if f.is_file()) // 2**20
    return {
        "files": removed, "cached_answers": cached, "index_messages": done, "models_mb": size,
        "models_over": size > MODELS_MAX_MB,
    }  # fmt: skip


_RAW = """
select d.raw_ref from documents d
group by d.raw_ref
having max(d.collected_at) < now() - make_interval(days => :days)
   and bool_and(d.hold is null and not d.injection_suspected and (
         d.duplicate_of is not null
         or exists (select 1 from processing_steps p
                    where p.document_id = d.id and p.step = 'claims')))
   and bool_and((d.meta->>'raw_deleted_at') is null)
limit 5000
"""


def drop_raw(settings: Settings, days: int) -> int:
    """Raw pages older than what the user asked to keep. Only those whose articles are all
    analysed: text, passages and claims stay, and each article says when its page was deleted."""
    from synoesis.core.db import session_scope
    from synoesis.core.storage import MinioObjectStore

    if not days:
        return 0
    store = MinioObjectStore(settings)
    with session_scope() as session:
        refs = list(session.scalars(text(_RAW), {"days": days}))
        for ref in refs:
            store.remove(ref)
        session.execute(
            text(
                "update documents set meta = coalesce(meta, '{}') || "
                "jsonb_build_object('raw_deleted_at', now()) where raw_ref = any(:refs)"
            ),
            {"refs": refs},
        )
    log.info("%s raw pages older than %s days deleted, as asked in the settings", len(refs), days)
    return len(refs)


def rotate(directory: Path, keep: int) -> list[Path]:
    """Delete automatic dumps beyond the `keep` most recent ones."""
    dumps = sorted(directory.glob(f"{AUTO_PREFIX}*.dump"), reverse=True)
    for old in dumps[max(1, keep) :]:
        old.unlink()
    return dumps[max(1, keep) :]


class BackupMissingError(RuntimeError):
    """Destructive maintenance refuses to run without a fresh pg_dump in var/backups/."""


def require_recent_backup(
    directory: Path = BACKUP_DIR, max_age_s: float = BACKUP_MAX_AGE_S
) -> Path:
    dumps = sorted(directory.glob("*.dump"), key=lambda p: p.stat().st_mtime)
    if not dumps or time.time() - dumps[-1].stat().st_mtime > max_age_s:
        raise BackupMissingError(
            "no pg_dump younger than 6 h in var/backups/: run `make backup` first"
        )
    return dumps[-1]


def _deleted(session: Session, statement: Any) -> int:
    result = session.execute(statement)
    return result.rowcount if isinstance(result, CursorResult) else 0


def purge_fake(session: Session) -> dict[str, int]:
    """Remove everything derived from the fake LLM.

    Events, contradictions and relations are all computed from claims, so they are rebuilt
    from scratch: every claim is dropped (structured claims are free to recompute) and every
    document goes back to the claims step. Entities and mentions (GLiNER) are kept.
    """
    counts = {
        "fake_claims": session.scalar(
            select(func.count()).select_from(Claim).where(Claim.extractor == "fake")
        )
        or 0
    }
    for name, model in (
        ("contradictions", Contradiction),
        ("event_updates", EventUpdate),
        ("relations", Relation),
        ("claims", Claim),
        ("events", Event),
    ):
        counts[name] = _deleted(session, delete(model))
    counts["claim_steps"] = _deleted(
        session, delete(ProcessingStep).where(ProcessingStep.step == "claims")
    )
    counts["fake_cache"] = _deleted(session, delete(LLMCache).where(LLMCache.model == "fake"))
    # Simulated calls must not eat into today's real token budget.
    counts["fake_usage"] = _deleted(session, delete(LLMUsage).where(LLMUsage.provider == "fake"))
    return counts


def fake_rows(session: Session) -> int:
    claims = session.scalar(
        select(func.count()).select_from(Claim).where(Claim.extractor == "fake")
    )
    relations = session.scalar(
        select(func.count()).select_from(Relation).where(Relation.extractor == "fake")
    )
    return (claims or 0) + (relations or 0)


def decode_entities(session: Session) -> list[str]:
    """Decode chunks left with HTML entities by double-escaped feeds; returns their ids."""
    rows = session.execute(
        select(Chunk.id, Chunk.text).where(Chunk.text.op("~")(ENTITY.pattern))
    ).all()
    fixed = []
    for chunk_id, body in rows:
        if ENTITY.search(body):
            # embedding_model=None: the chunk is re-encoded right after.
            session.execute(
                update(Chunk)
                .where(Chunk.id == chunk_id)
                .values(text=html.unescape(body), embedding_model=None)
            )
            fixed.append(str(chunk_id))
    return fixed
