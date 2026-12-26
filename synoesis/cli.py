"""`synoesis` maintenance command line."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console

from synoesis.core.config import get_settings
from synoesis.core.heavy import heavy_command
from synoesis.doctor import doctor

app = typer.Typer(help="SYNOESIS maintenance commands", no_args_is_help=True)
app.command()(doctor)


@app.callback()
def main() -> None:
    """Keep subcommands even while there is a single one."""


console = Console()


@app.command()
def backup() -> None:
    """pg_dump of the project database into var/backups/ (custom format). A manual dump is
    never removed by the rotation."""
    from synoesis.maintenance import dump_database

    target = dump_database(get_settings(), prefix="synoesis-")
    console.print(f"backup: {target} ({target.stat().st_size // 1024} KiB)")


@app.command("replay")
def replay_command(
    source: str = typer.Option(..., help="Source id"),
    since: str = typer.Option(..., help="Collection date, YYYY-MM-DD"),
    steps: str = typer.Option("normalize", help="Comma separated: normalize, entities, claims"),
) -> None:
    """Rebuild the documents of a source from its raw zone, without collecting again."""
    from synoesis.core.storage import MinioObjectStore
    from synoesis.ingest.core.runner import build_services
    from synoesis.ingest.replay import parse_since, replay
    from synoesis.projections.weaviate_sync import drain_outbox

    settings = get_settings()
    store = MinioObjectStore(settings)
    services = build_services(settings, store)
    wanted = tuple(x.strip() for x in steps.split(",") if x.strip())
    stats = replay(settings, store, services.processor, source, parse_since(since), wanted)
    drain_outbox(settings)
    console.print({**vars(stats), "documents": len(stats.documents)})
    if {"entities", "claims"} & set(wanted):
        console.print("reopened steps run with the next `synoesis-enrich run`")


llm_app = typer.Typer(help="Model quotas and background queue", no_args_is_help=True)
app.add_typer(llm_app, name="llm")


@llm_app.command("models")
def llm_models() -> None:
    """Which configured models the provider serves."""
    from synoesis.llm.provider import check_models

    console.print(check_models(get_settings()))


@llm_app.command("backlog")
def llm_backlog() -> None:
    """Queue the documents that refused calls had closed (priority 4, any age)."""
    from synoesis.core.db import session_scope
    from synoesis.enrich.backlog import enqueue_backlog

    with session_scope() as session:
        console.print(enqueue_backlog(session))


@llm_app.command("status")
def llm_status() -> None:
    from synoesis.core.db import session_scope
    from synoesis.enrich.backlog import progress
    from synoesis.llm.queue import queue_state

    with session_scope(readonly=True) as session:
        for row in queue_state(session):
            console.print(row)
        console.print({"backlog": progress(session)})


@llm_app.command("simulate")
def llm_simulate(documents: int = typer.Option(250, help="Documents collected in the day")) -> None:
    """Virtual day of flow against the quotas (no model call)."""
    from synoesis.llm.simulate import Flow, simulate_day

    console.print(simulate_day(get_settings(), Flow(documents=documents)))


@llm_app.command("run")
def llm_run(
    minutes: float = typer.Option(10.0),
    kinds: str = typer.Option("", help="Comma separated task kinds (all by default)"),
) -> None:
    """Work through the queue now, within the quota reserves."""
    from synoesis.enrich.pipeline import Enricher, EnrichStats
    from synoesis.enrich.runner import build_enrich_services, queue_handlers
    from synoesis.enrich.tasks import batch_sizes
    from synoesis.llm.queue import run_queue

    settings = get_settings()
    services = build_enrich_services(settings)
    stats = EnrichStats()
    handlers = queue_handlers(settings, Enricher(services), stats, services.extractor.provider)
    if kinds:
        handlers = {k: handlers[k] for k in kinds.split(",")}
    done = run_queue(handlers, minutes * 60, batch_sizes(settings))
    console.print(vars(done))
    console.print({k: v for k, v in vars(stats).items() if v})


classifier_app = typer.Typer(help="Local event classifier", no_args_is_help=True)
app.add_typer(classifier_app, name="classifier")


@classifier_app.command("label")
def classifier_label(limit: int = typer.Option(300, help="Documents to label")) -> None:
    """Queue documents for distillation (priority 5), balanced between languages."""
    from synoesis.analysis.classifier import queue_training_documents
    from synoesis.core.db import session_scope

    with session_scope() as session:
        console.print(f"{queue_training_documents(session, limit)} document(s) queued")


@classifier_app.command("train")
def classifier_train() -> None:
    """Train, cross-validate and activate a new version. The `events` bench is excluded."""
    from synoesis.analysis.classifier import train
    from synoesis.core.db import session_scope
    from synoesis.processing.embeddings import embedder_from_settings

    settings = get_settings()
    with session_scope() as session:
        result = train(session, settings, embedder_from_settings(settings))
    console.print({k: v for k, v in result.items() if k != "confusion"})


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


@app.command("rescore")
def rescore_command() -> None:
    """Confidence of the old investigations, computed again with the current rule."""
    from synoesis.agents.t2.rescore import rescore
    from synoesis.api.deps import source_reliability
    from synoesis.core.db import session_scope

    with session_scope() as session:
        console.print(rescore(session, source_reliability))


@app.command("rebuild-records")
def rebuild_records_command() -> None:
    """Dataset records read by the language model before v0.5: one event each, no model."""
    from synoesis.core.db import session_scope
    from synoesis.enrich.records import rebuild_records

    with session_scope() as session:
        console.print(rebuild_records(session))
        console.print("reopened records are read with the next `synoesis-enrich run`")


@app.command("relocate")
@heavy_command("relocate")
def relocate_command() -> None:
    """Find the country of the events that have none (coordinates, place, or text)."""
    from synoesis.core.db import session_scope
    from synoesis.enrich.relocate import relocate

    with session_scope() as session:
        console.print(relocate(session))


@app.command("reclassify")
def reclassify_command(limit: int = typer.Option(0, help="0 means every event")) -> None:
    """Classify the stored events again with the local model. The previous category stays in
    the event history, and an analyst's decision is never replaced."""
    from synoesis.analysis.reclassify import reclassify_events
    from synoesis.core.db import session_scope
    from synoesis.processing.embeddings import embedder_from_settings

    settings = get_settings()
    with session_scope() as session:
        stats = reclassify_events(
            session, settings, embedder_from_settings(settings), limit or None
        )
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
    minutes: float = typer.Option(20.0, help="Stop after this many minutes"),
    redo: str = typer.Option("", help="Languages to translate again (older version), e.g. ko,uk"),
) -> None:
    """Queue the documents never translated, then run the local translation queue."""
    import time
    from datetime import datetime

    from sqlalchemy import delete, select

    from synoesis.core.db import session_scope
    from synoesis.core.models import Document, Translation
    from synoesis.enrich.runner import translate_apart
    from synoesis.llm.queue import BACKLOG, enqueue_tasks
    from synoesis.processing.mt import VERSION, base, route

    again = {x.strip() for x in redo.split(",") if x.strip()}
    with session_scope() as session:
        rows = session.execute(select(Document.id, Document.language, Document.meta)).tuples()
        missing = [
            str(doc_id)
            for doc_id, language, meta in rows
            if route(language, "fr")
            and (
                "version" not in (done := ((meta or {}).get("translations") or {}).get("fr") or {})
                or (base(language) in again and done["version"] != VERSION)
            )
        ]
        if again:  # the cache answers with the old version otherwise
            session.execute(
                delete(Translation).where(
                    Translation.source_language.in_(again), Translation.version != VERSION
                )
            )
        enqueue_tasks(session, "translate", missing, BACKLOG)
    console.print({"queued": len(missing)})
    end = time.monotonic() + minutes * 60
    while (left := end - time.monotonic()) > 0:
        done = translate_apart(min(left, 300))
        console.print(f"{datetime.now():%H:%M} {done}")
        if done.startswith("0 done"):
            break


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
@heavy_command("forecast")
def forecast_run() -> None:
    """Sync questions, backtest, issue today's forecasts and resolve due ones."""
    from synoesis.forecast.runner import run_cycle

    stats = run_cycle(get_settings())
    for name, value in vars(stats).items():
        console.print(f"{name}: {value}")


@forecast_app.command("monthly")
@heavy_command("monthly forecast")
def forecast_monthly(
    refresh: bool = typer.Option(False, help="Download the latest UCDP release first"),
    force: bool = typer.Option(False, help="Run the backtest again for the same release"),
) -> None:
    """Monthly deaths: chronological backtest, then the forecasts of the next three months."""
    from synoesis.core.storage import MinioObjectStore
    from synoesis.forecast.monthly import run_monthly
    from synoesis.forecast.panel import refresh_panel

    settings = get_settings()
    store = MinioObjectStore(settings)
    if refresh:
        console.print(refresh_panel(store, settings.user_agent))
    console.print(run_monthly(store, settings.user_agent, force))


@app.command("mcp")
def mcp_command() -> None:
    """Read-only MCP server on this machine (needs MCP_TOKEN)."""
    from synoesis.mcp_server import serve

    serve()


@app.command("weak-signals")
@heavy_command("novelty")
def weak_signals_command() -> None:
    """Weak signals, narratives and near-identical posts of the last days."""
    from synoesis.worker import watch_novelty

    console.print(watch_novelty(get_settings()))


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
