"""One-off maintenance operations, each guarded by a recent database backup."""

from __future__ import annotations

import html
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import CursorResult, delete, func, select, update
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
    ProcessingStep,
    Relation,
)
from synoesis.processing.normalize import ENTITY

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
