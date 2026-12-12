"""`synoesis` maintenance command line."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime

import typer
from rich.console import Console

from synoesis.doctor import doctor

app = typer.Typer(help="SYNOESIS maintenance commands", no_args_is_help=True)
app.command()(doctor)


@app.callback()
def main() -> None:
    """Keep subcommands even while there is a single one."""


console = Console()


@app.command()
def backup() -> None:
    """pg_dump of the project database into var/backups/ (custom format)."""
    from synoesis.core.config import get_settings
    from synoesis.maintenance import BACKUP_DIR

    settings = get_settings()
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / f"synoesis-{datetime.now(UTC):%Y%m%d-%H%M%S}.dump"
    user = settings.database_url.split("://", 1)[1].split(":", 1)[0]
    database = settings.database_url.rsplit("/", 1)[-1]
    with target.open("wb") as out:
        subprocess.run(
            [
                "docker",
                "compose",
                "exec",
                "-T",
                "postgres",
                "pg_dump",
                "-U",
                user,
                "-d",
                database,
                "-Fc",
                "-Z",
                "6",
            ],
            stdout=out,
            check=True,
        )
    console.print(f"backup: {target} ({target.stat().st_size // 1024} KiB)")


@app.command("purge-fake")
def purge_fake_command() -> None:
    """Drop everything derived from the fake LLM; claims are then re-extracted by enrich."""
    from synoesis.core.db import session_scope
    from synoesis.maintenance import purge_fake, require_recent_backup

    console.print(f"backup found: {require_recent_backup().name}")
    with session_scope() as session:
        counts = purge_fake(session)
    console.print(counts)


@app.command("fix-entities")
def fix_entities() -> None:
    """Decode chunks left with HTML entities, re-encode them and refresh Weaviate."""
    from synoesis.core.config import get_settings
    from synoesis.core.db import session_scope
    from synoesis.maintenance import decode_entities, require_recent_backup
    from synoesis.processing.embeddings import embedder_from_settings
    from synoesis.processing.pipeline import reembed_stale
    from synoesis.projections.weaviate_sync import drain_outbox

    require_recent_backup()
    settings = get_settings()
    with session_scope() as session:
        fixed = decode_entities(session)
    if fixed:
        embedder = embedder_from_settings(settings)
        with session_scope() as session:
            reembed_stale(session, embedder, batch_size=len(fixed))
        drain_outbox(settings)
    console.print(f"{len(fixed)} chunk(s) decoded and re-indexed")


if __name__ == "__main__":
    app()
