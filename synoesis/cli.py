"""`synoesis` maintenance command line."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime

import typer
from rich.console import Console

from synoesis.core.config import get_settings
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


forecast_app = typer.Typer(help="Forecast Engine (deterministic, no LLM)", no_args_is_help=True)
app.add_typer(forecast_app, name="forecast")


@forecast_app.command("load-ucdp")
def forecast_load_ucdp() -> None:
    """Download UCDP GED (per-country files on HDX) once and store it as Parquet in MinIO."""
    from synoesis.core.storage import MinioObjectStore
    from synoesis.forecast.data import download_ucdp

    settings = get_settings()
    count = download_ucdp(MinioObjectStore(settings), settings.user_agent)
    console.print(f"UCDP GED: {count} events stored")


@forecast_app.command("run")
def forecast_run() -> None:
    """Sync questions, backtest, issue today's forecasts and resolve due ones."""
    from synoesis.forecast.runner import run_cycle

    stats = run_cycle(get_settings())
    for name, value in vars(stats).items():
        console.print(f"{name}: {value}")


@forecast_app.command("foresight")
def forecast_foresight(country: str = "ML") -> None:
    """Write three Foresight scenarios for a country from the latest forecasts."""
    from synoesis.agents.foresight import generate
    from synoesis.agents.verification import Verifier
    from synoesis.core.db import session_scope
    from synoesis.llm.provider import build_provider
    from synoesis.llm.usage import sql_recorder

    settings = get_settings()
    provider = None
    try:
        provider = build_provider(settings, sql_recorder())
    except Exception as exc:
        console.print(f"LLM indisponible ({type(exc).__name__}) : scénarios de repli")
    with session_scope() as session:
        rows = generate(session, country.upper(), provider, Verifier(None))
    console.print(f"{len(rows)} scénario(s) pour {country.upper()}")


alerts_app = typer.Typer(help="Watchlists and deterministic alerts", no_args_is_help=True)
app.add_typer(alerts_app, name="alerts")


@alerts_app.command("seed")
def alerts_seed() -> None:
    """Create the three default watchlists if they are missing."""
    from synoesis.alerts.runner import seed_watchlists
    from synoesis.core.db import session_scope

    with session_scope() as session:
        created = seed_watchlists(session)
    console.print(f"{created} watchlist(s) créée(s)")


@alerts_app.command("run")
def alerts_run(notify: bool = True) -> None:
    """Evaluate watchlist rules and notify critical alerts."""
    from synoesis.alerts.runner import run_cycle

    stats = run_cycle(get_settings(), notify=notify)
    for name, value in stats.items():
        console.print(f"{name}: {value}")


signals_app = typer.Typer(help="Physical signal connectors", no_args_is_help=True)
app.add_typer(signals_app, name="signals")


@signals_app.command("run")
def signals_run() -> None:
    """Collect OpenSky, AISStream, IODA and PortWatch once."""
    from synoesis.signals.runner import run_cycle

    stats = run_cycle(get_settings())
    for name, value in stats.items():
        console.print(f"{name}: {value}")


if __name__ == "__main__":
    app()
