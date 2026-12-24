"""`synoesis` maintenance command line."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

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


@app.command("reclassify")
def reclassify_command(limit: int = typer.Option(0, help="0 means every event not yet on taxonomy-v2")) -> None:
    """Assign the current taxonomy. The previous category is kept on the event and in its history."""
    from synoesis.analysis.reclassify import reclassify_events
    from synoesis.core.db import session_scope

    with session_scope() as session:
        stats = reclassify_events(session, None if limit == 0 else limit)
    console.print(stats)


@app.command("materialize-graph")
def materialize_graph_command() -> None:
    """Store stance versions and faction hypotheses. Safe to run again."""
    from synoesis.analysis.persist import materialize_factions, materialize_stances
    from synoesis.core.db import session_scope

    with session_scope() as session:
        stances = materialize_stances(session)
        factions = materialize_factions(session)
    console.print({"stances": stances, "factions": factions})


@app.command("correlate")
def correlate_command() -> None:
    """Store cross-domain event links. Similarity is never written as causality."""
    from synoesis.analysis.correlate import materialize_correlations
    from synoesis.core.db import session_scope

    with session_scope() as session:
        stats = materialize_correlations(session)
    console.print(stats)


@app.command("communities")
def communities_command() -> None:
    """Detect graph communities. A weak partition writes no group."""
    from synoesis.analysis.communities import materialize_communities
    from synoesis.core.db import session_scope

    with session_scope() as session:
        stats = materialize_communities(session)
    console.print(stats)


@app.command("classify-llm")
def classify_llm_command(limit: int = typer.Option(0, help="0 uses classify_max_calls")) -> None:
    """Classify a batch with the language model. The lexical category stays in place."""
    from synoesis.analysis.classify_llm import classify_batch
    from synoesis.core.db import session_scope

    settings = get_settings()
    with session_scope() as session:
        stats = classify_batch(session, settings, None if limit == 0 else limit)
    console.print(stats)


@app.command("translate-missing")
def translate_missing_command(
    limit: int = typer.Option(15, help="Maximum new translations"),
    lang: str = typer.Option("fr"),
) -> None:
    """Translate documents that have no cached translation. Cached rows are skipped."""
    from synoesis.analysis.translate import cached_translation, ensure_translation
    from synoesis.core.db import session_scope
    from synoesis.core.models import Document
    from synoesis.llm.budgets import BudgetExceeded
    from synoesis.llm.provider import LLMError
    from sqlalchemy import select

    settings = get_settings()
    done = skipped = errors = 0
    with session_scope() as session:
        for document in session.scalars(select(Document).order_by(Document.collected_at.desc())):
            if cached_translation(document, lang) is not None:
                skipped += 1
                continue
            if done >= limit:
                break
            try:
                ensure_translation(session, document, settings, lang)
            except (LLMError, BudgetExceeded):
                errors += 1
                break
            done += 1
    console.print({"translated": done, "skipped": skipped, "errors": errors})


@app.command("reclassify-lexical")
def reclassify_lexical() -> None:
    """Revise operational categories with taxonomy-v3. The original lexical label is kept."""
    from synoesis.analysis.reclassify import revise_lexical
    from synoesis.core.db import session_scope

    with session_scope() as session:
        console.print(revise_lexical(session))


@app.command("quality")
def quality_command() -> None:
    """Score classification, relations, correlations, communities, investigations, translations and search."""
    from synoesis.analysis.quality import evaluate
    from synoesis.core.db import session_scope

    with session_scope() as session:
        metrics = evaluate(session)
    console.print(metrics)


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


@forecast_app.command("refresh-ucdp")
def forecast_refresh_ucdp() -> None:
    """Add the monthly UCDP candidate releases, so that recent forecasts can be resolved."""
    from synoesis.core.storage import MinioObjectStore
    from synoesis.forecast.data import refresh_ucdp

    settings = get_settings()
    key, count = refresh_ucdp(MinioObjectStore(settings), settings.user_agent)
    console.print(f"{key}: {count} events stored")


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


@app.command("scan-bundle")
def scan_bundle_command(
    root: Path = typer.Option(Path("frontend/.next"), help="Production build to scan"),
) -> None:
    """Fail if a secret (pattern or .env value) appears in the front's production bundle."""
    from synoesis.bundle_scan import scan, secret_values

    if not root.exists():
        console.print(f"[red]{root} absent: run `pnpm build` first[/red]")
        raise typer.Exit(2)
    findings = scan(root, secret_values(Path(".env")))
    for finding in findings:
        console.print(f"[red]KO[/red] {finding.what} in {finding.path}")
    if findings:
        raise typer.Exit(1)
    console.print("OK: no secret in the bundle")


if __name__ == "__main__":
    app()
