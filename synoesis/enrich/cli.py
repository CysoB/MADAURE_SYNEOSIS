"""synoesis-enrich: geonames | run | status | neo4j-sync | neo4j-rebuild."""

from __future__ import annotations

from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy import func, select

from synoesis.core.config import get_settings
from synoesis.core.heavy import heavy_command
from synoesis.core.logging import setup_logging

app = typer.Typer(help="R4/R5 enrichment: entities, claims, events, graph.", no_args_is_help=True)
console = Console()


@app.callback()
def _setup() -> None:
    setup_logging(get_settings().log_level)


@app.command()
def geonames(download: bool = True) -> None:
    """Download (once) and load the GeoNames dump into PostGIS (offline gazetteer)."""
    from synoesis.core.db import session_scope
    from synoesis.enrich import gazetteer

    settings = get_settings()
    if download:
        gazetteer.download(settings.geonames_dir)
    data = gazetteer.read_dump(settings.geonames_dir)
    with session_scope() as session:
        console.print(gazetteer.load_into_db(session, data))


@app.command()
@heavy_command("enrich")
def run(
    limit: Annotated[int, typer.Option(help="Documents per step")] = 200,
    claims: Annotated[bool, typer.Option(help="Also extract claims and build events")] = True,
    max_minutes: Annotated[
        float | None, typer.Option(help="Stop starting new documents after this many minutes")
    ] = None,
) -> None:
    """Incremental enrichment of new or modified documents."""
    import time

    from sqlalchemy.exc import OperationalError

    from synoesis.core.telemetry import setup_telemetry
    from synoesis.enrich.runner import build_enrich_services, run_enrichment

    settings = get_settings()
    setup_telemetry("synoesis-enrich", settings)
    services = build_enrich_services(settings)
    deadline = time.monotonic() + max_minutes * 60 if max_minutes else None
    # The pass is incremental: after a lost database connection it resumes where it stopped.
    for attempt in range(1, 6):
        left = deadline - time.monotonic() if deadline else None
        if left is not None and left <= 0:
            return
        try:
            stats = run_enrichment(settings, services, limit, claims, left)
            break
        except OperationalError as exc:
            console.print(
                f"[yellow]database unavailable ({type(exc.orig).__name__}), "
                f"retry {attempt}/5 in 60 s[/yellow]"
            )
            time.sleep(60)
    else:
        raise typer.Exit(1)
    table = Table(title="enrichment")
    for name, value in vars(stats).items():
        if name != "errors":
            table.add_row(name, str(value))
    console.print(table)
    for error in stats.errors[:10]:
        console.print(f"[yellow]{error}[/yellow]")


@app.command()
@heavy_command("translate")
def translate(seconds: float = 240.0) -> None:
    """One slice of the local translation queue."""
    from synoesis.enrich.runner import run_translations

    stats = run_translations(get_settings(), seconds)
    print(f"{stats.done} done, {stats.failed} failed, {stats.deferred} deferred")


@app.command()
def status() -> None:
    """Counts of the R4/R5 tables and today's LLM token use."""
    from synoesis.core.db import session_scope
    from synoesis.core.models import Claim, Contradiction, Entity, Event, Mention, Relation
    from synoesis.llm.usage import tokens_used_today

    settings = get_settings()
    table = Table(title="R4/R5")
    with session_scope(readonly=True) as session:
        for model in (Mention, Entity, Claim, Event, Contradiction, Relation):
            count = session.scalar(select(func.count()).select_from(model))
            table.add_row(model.__tablename__, str(count))
        linked = session.scalar(select(func.count()).where(Entity.wikidata_qid.is_not(None)))
        table.add_row("entities with QID", str(linked))
        used = tokens_used_today(session)
    table.add_row("LLM tokens today", f"{used} / {settings.llm_daily_token_budget}")
    console.print(table)


@app.command("neo4j-sync")
def neo4j_sync() -> None:
    """Project pending graph changes into Neo4j (profile `graph`)."""
    from synoesis.graph.neo4j_sync import drain_graph_outbox

    console.print(f"projected {drain_graph_outbox(get_settings())} relation(s) to Neo4j")


@app.command("neo4j-rebuild")
def neo4j_rebuild() -> None:
    """Re-enqueue every relation, then project them (rebuilds the projection)."""
    from synoesis.core.db import session_scope
    from synoesis.graph.neo4j_sync import drain_graph_outbox, rebuild

    with session_scope() as session:
        console.print(f"{rebuild(session)} relation(s) enqueued")
    console.print(f"projected {drain_graph_outbox(get_settings())} relation(s) to Neo4j")


if __name__ == "__main__":
    app()
