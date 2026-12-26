"""synoesis-ingest: add | test | run | health (+ seed, activate, reconcile, reembed)."""

from __future__ import annotations

from itertools import islice
from pathlib import Path
from typing import Annotated

import typer
import yaml
from rich.console import Console
from rich.table import Table

from synoesis.core.config import get_settings
from synoesis.core.heavy import give_way, heavy_command
from synoesis.core.logging import setup_logging
from synoesis.core.storage import MemoryObjectStore
from synoesis.ingest.connectors.base import build_context
from synoesis.ingest.core.models import SourceConfig, SourceStatus
from synoesis.ingest.core.registry import RegistryError, build_connector, load_registry
from synoesis.processing.normalize import html_to_text

app = typer.Typer(help="SYNOESIS ingestion: source registry and collection.", no_args_is_help=True)
console = Console()


def _registry() -> list[SourceConfig]:
    try:
        return load_registry(get_settings().sources_dir)
    except RegistryError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc


def _find(source_id: str) -> SourceConfig:
    for cfg in _registry():
        if cfg.id == source_id:
            return cfg
    console.print(f"[red]unknown source {source_id!r}[/red]")
    raise typer.Exit(2)


@app.callback()
def _setup() -> None:
    setup_logging(get_settings().log_level)


@app.command()
def seed() -> None:
    """Load the YAML registry into PostgreSQL (existing statuses are kept)."""
    from synoesis.core.db import session_scope
    from synoesis.ingest.core.health import upsert_source
    from synoesis.ingest.core.ownership import seed_ownership

    configs = _registry()
    with session_scope() as session:
        for cfg in configs:
            upsert_source(session, cfg)
        session.flush()
        filled = seed_ownership(session)
    console.print(
        f"[green]{len(configs)} source(s) synchronized, {filled} sheet field(s) filled[/green]"
    )


@app.command()
def add(
    file: Annotated[Path, typer.Argument(help="YAML file with one or more source entries")],
    into: Annotated[str, typer.Option(help="Registry file to append to")] = "local.yaml",
) -> None:
    """Validate new source(s), run a health check, register them in probation."""
    from synoesis.ingest.core.admin import SourceExistsError, add_sources

    raw = yaml.safe_load(file.read_text(encoding="utf-8"))
    try:
        checked = add_sources(raw if isinstance(raw, list) else [raw], get_settings(), into)
    except (RegistryError, SourceExistsError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    for cfg, status in checked:
        console.print(
            f"{cfg.id}: health {'[green]OK' if status.ok else '[yellow]FAILED'}[/] {status.detail}"
        )
    console.print(f"[green]{len(checked)} source(s) added to {into} in probation[/green]")
    try:
        seed()
    except Exception as exc:  # database not running: registry file is still updated
        console.print(
            f"[yellow]database not updated ({type(exc).__name__}); run `make seed` later[/yellow]"
        )


@app.command()
def test(source_id: str, limit: int = 5) -> None:
    """Dry-run collection of one source: prints items, stores nothing."""
    cfg = _find(source_id)
    ctx = build_context(get_settings(), MemoryObjectStore())
    try:
        items = list(islice(build_connector(cfg, ctx).fetch(None), limit))
    finally:
        ctx.http.close()
    table = Table(title=f"{cfg.id} ({cfg.kind}) - {len(items)} item(s)")
    for column in ("published", "title", "url", "summary"):
        table.add_column(column, overflow="fold")
    for item in items:
        table.add_row(
            item.published_at.isoformat() if item.published_at else "-",
            item.title,
            item.url,
            html_to_text(item.summary)[:160] if item.summary else "",
        )
    console.print(table)


@app.command()
@heavy_command("collecte")
def run(
    source: Annotated[str | None, typer.Option(help="Only these ids, comma separated")] = None,
    project: Annotated[
        bool, typer.Option(help="Update Weaviate from the outbox afterwards")
    ] = True,
) -> None:
    """Collect and process sources (all non-retired sources by default)."""
    from synoesis.core.db import session_scope
    from synoesis.core.storage import MinioObjectStore
    from synoesis.core.telemetry import setup_telemetry
    from synoesis.ingest.core.runner import build_services, run_source, runnable_sources
    from synoesis.processing.embeddings import EmbedderUnavailableError
    from synoesis.projections.weaviate_sync import drain_outbox

    settings = get_settings()
    setup_telemetry("synoesis-ingest", settings)
    services = build_services(settings, MinioObjectStore(settings))
    try:  # fail fast: without the model every source would fail after its fetch
        services.processor.embedder.embed(["warm-up"])
    except EmbedderUnavailableError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    with session_scope() as session:
        wanted = source.split(",") if source else [None]
        configs = [cfg for one in wanted for cfg in runnable_sources(session, one)]
    table = Table(title="ingestion")
    for column in ("source", "fetched", "new", "dup", "updated", "suspected", "error"):
        table.add_column(column, overflow="fold")
    for cfg in configs:
        give_way()
        try:
            s = run_source(cfg, services)
            table.add_row(
                cfg.id,
                str(s.fetched),
                str(s.new),
                str(s.duplicate),
                str(s.updated),
                str(s.suspected),
                "",
            )
        except Exception as exc:
            table.add_row(
                cfg.id, "-", "-", "-", "-", "-", f"{type(exc).__name__}: {str(exc)[:120]}"
            )
    console.print(table)
    if project:
        console.print(f"projected {drain_outbox(settings)} outbox event(s) to Weaviate")


@app.command()
def discover(sites: Annotated[list[str], typer.Argument(help="Home page or feed URLs")]) -> None:
    """Find the feeds of these sites, robots.txt first. Nothing is stored or registered."""
    from synoesis.ingest.discover import discover_many
    from synoesis.processing.language import detect_language

    for found in discover_many(
        sites, get_settings().user_agent, lambda t: detect_language(t, None)
    ):
        console.print(found)


@app.command()
def health(
    save: Annotated[bool, typer.Option(help="Record results in the database")] = True,
) -> None:
    """Health check of the whole registry."""
    from synoesis.ingest.core.health import check_all, record_health

    configs = _registry()
    results = check_all(configs, get_settings())
    table = Table(title="registry health")
    for column in ("source", "kind", "status", "health", "latency", "detail"):
        table.add_column(column, overflow="fold")
    by_id = {c.id: c for c in configs}
    for r in results:
        cfg = by_id[r.source_id]
        table.add_row(
            r.source_id,
            cfg.kind,
            cfg.status.value,
            "[green]OK" if r.ok else "[red]KO",
            f"{r.latency_ms} ms" if r.latency_ms else "-",
            r.detail[:100],
        )
    console.print(table)
    console.print(f"{sum(r.ok for r in results)}/{len(results)} healthy")
    if save:
        try:
            from synoesis.core.db import session_scope

            with session_scope() as session:
                for r in results:
                    record_health(session, r)
        except Exception as exc:
            console.print(f"[yellow]health not saved ({type(exc).__name__})[/yellow]")


@app.command()
def activate(source_id: str, status: SourceStatus = SourceStatus.active) -> None:
    """Human validation: move a source out of probation (or set another status)."""
    from synoesis.core.db import session_scope
    from synoesis.ingest.core.health import set_status

    with session_scope() as session:
        set_status(session, source_id, status, actor="cli")
    console.print(f"{source_id} -> {status.value}")


@app.command()
def reconcile() -> None:
    """Compare PostgreSQL and Weaviate, re-project what diverges."""
    from synoesis.projections.weaviate_sync import drain_outbox, reconcile_projection

    settings = get_settings()
    console.print(reconcile_projection(settings))
    console.print(f"projected {drain_outbox(settings)} event(s)")


@app.command()
def reembed(batch_size: int = 64) -> None:
    """Re-encode chunks made with another embedding model, then rebuild the Weaviate
    collection (vector dimensions may differ between models)."""
    from synoesis.core.db import session_scope
    from synoesis.processing.embeddings import embedder_from_settings
    from synoesis.processing.pipeline import reembed_stale
    from synoesis.projections.weaviate_sync import (
        connect_weaviate,
        drain_outbox,
        reconcile_projection,
    )

    settings = get_settings()
    embedder = embedder_from_settings(settings)
    total = 0
    while True:
        with session_scope() as session:
            done = reembed_stale(session, embedder, batch_size)
        if done == 0:
            break
        total += done
        console.print(f"{total} chunk(s) re-encoded with {embedder.model_name}")
    if total == 0:
        console.print("nothing to re-encode")
        return
    client = connect_weaviate(settings)
    try:
        client.collections.delete(settings.weaviate_collection)
    finally:
        client.close()
    console.print(reconcile_projection(settings))
    console.print(f"projected {drain_outbox(settings)} outbox event(s) to Weaviate")


@app.command()
@heavy_command("reindex")
def reindex(
    language: str = typer.Option("", help="Only this language"),
    pending: bool = typer.Option(False, help="Only what changed since the last projection"),
) -> None:
    """Write every document again in the search index, in place and by batches: the search
    keeps answering meanwhile. For a change of the indexed fields, not of the vectors."""
    from sqlalchemy import select

    from synoesis.core.db import session_scope
    from synoesis.core.models import Document
    from synoesis.core.outbox import DOCUMENT_INDEXED, enqueue
    from synoesis.projections.weaviate_sync import drain_outbox

    if pending:
        console.print(f"{drain_outbox(get_settings())} change(s) written")
        return
    with session_scope() as session:
        query = select(Document.id)
        if language:
            query = query.where(Document.language == language)
        ids = list(session.scalars(query))
        for document_id in ids:
            enqueue(session, "document", str(document_id), DOCUMENT_INDEXED, {"reason": "reindex"})
    console.print(f"{len(ids)} document(s) queued, {drain_outbox(get_settings())} written")


if __name__ == "__main__":
    app()
