"""python -m synoesis.eval seed | run --suite all --tag T [--compare T] | compare | calibrate"""

from __future__ import annotations

from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.heavy import heavy_command

app = typer.Typer(help="SYNOESIS evaluation bench", no_args_is_help=True)
console = Console()


@app.callback()
def main() -> None:
    from synoesis.core.logging import setup_logging

    setup_logging(get_settings().log_level)


def _show_labels(name: str, metrics: dict[str, Any]) -> None:
    """Dev and test, validated and proposed labels: never one figure for all of them."""
    from synoesis.eval.annotation import SUITES, frozen_state
    from synoesis.eval.schemas import load_items

    parts = [
        f"{label} {row['score']} (n={row['items']})"
        for label, row in (metrics.get("by_label") or {}).items()
        if row["items"]
    ]
    if name in SUITES:
        parts.append(f"jeu de test figé : {frozen_state(name, load_items(name, SUITES[name]))}")
    if parts:
        console.print("   " + " · ".join(parts))


def _show(tag: str, reference: str) -> bool:
    from synoesis.eval.store import compare

    with session_scope(readonly=True) as session:
        rows = compare(session, tag, reference)
    table = Table(title=f"{reference} -> {tag}")
    for column in ("suite", "metric", reference, tag, ""):
        table.add_column(column)
    for row in rows:
        state = {None: "non mesuré", True: "[red]RÉGRESSION[/red]", False: "ok"}[row["regression"]]
        shown = ["—" if v is None else str(v) for v in (row["before"], row["after"])]
        table.add_row(row["suite"], row["metric"], *shown, state)
    console.print(table)
    return any(row["regression"] for row in rows)


@app.command()
@heavy_command("bench")
def run(
    suite: str = typer.Option("all", help="Suite name, or all"),
    tag: str = typer.Option(..., help="Version measured"),
    compare: str = typer.Option("", help="Reference tag: exit code 1 on any regression"),
) -> None:
    from synoesis.eval.annotation import save_uncertainty
    from synoesis.eval.store import save
    from synoesis.eval.suites import RUNNERS
    from synoesis.llm.shares import bench

    if suite != "all" and suite not in RUNNERS:
        raise typer.BadParameter(f"unknown suite {suite!r} ({', '.join(RUNNERS)})")
    bench.set(True)  # its calls are paid by the share of the benches, not by the analyst's
    failed = False
    for name in RUNNERS if suite == "all" else [suite]:
        try:
            result = RUNNERS[name](get_settings())
        except Exception as exc:  # one broken suite must not hide the others
            console.print(f"[red]{name}: {type(exc).__name__}: {str(exc)[:300]}[/red]")
            failed = True
            continue
        with session_scope() as session:
            save(session, tag, name, result)
        if result.doubt:
            save_uncertainty(result.doubt)
        shown = {k: v for k, v in result.metrics.items() if isinstance(v, int | float | None)}
        console.print(f"[green]{name}[/green] ({result.items}): {shown}")
        _show_labels(name, result.metrics)
    regressed = _show(tag, compare) if compare else False
    if failed or regressed:
        raise typer.Exit(1)


@app.command("compare")
def compare_command(
    tag: str = typer.Argument(..., help="Version measured"),
    reference: str = typer.Argument(..., help="Reference version"),
) -> None:
    if _show(tag, reference):
        raise typer.Exit(1)


@app.command("gate")
def gate_command(
    model: list[str] = typer.Option(..., help="Model name(s) served by the provider"),
    tag: str = typer.Option("", help="Store the result under this tag"),
) -> None:
    """Entry test of a language model: extraction, labels, summary, judge (4 short calls)."""
    from synoesis.eval.metrics import SuiteResult
    from synoesis.eval.model_gate import gate
    from synoesis.eval.store import save

    rows = {name: gate(get_settings(), name) for name in model}
    for name, result in rows.items():
        console.print(name, result)
    if tag:
        with session_scope() as session:
            save(
                session, tag, "model_gate", SuiteResult({"models": rows}, 4 * len(rows), None, None)
            )


@app.command("calibrate")
def calibrate_command() -> None:
    """Propose NLI thresholds per language (NLI_THRESHOLDS); nothing is changed."""
    from synoesis.eval.calibrate import calibrate

    result = calibrate(get_settings())
    for language, row in result.items():
        console.print(f"{language}: {row}")
    kept = {k: list(v["proposal"]) for k, v in result.items() if v["adopt"]}
    console.print(f"NLI_THRESHOLDS={kept or '{} (les seuils par défaut suffisent)'}")


@app.command()
def seed(
    suite: list[str] = typer.Option(["retrieval", "nli_pairs", "events"]),
    force: bool = typer.Option(False, help="Overwrite a file that may hold reviewed labels"),
) -> None:
    from synoesis.eval.schemas import DATASETS
    from synoesis.eval.seed import seed as build

    existing = [name for name in suite if (DATASETS / f"{name}.jsonl").exists()]
    if existing and not force:
        console.print(f"[red]{', '.join(existing)} already exist (use --force)[/red]")
        raise typer.Exit(2)
    console.print(build(get_settings(), suite))


@app.command("translations")
@heavy_command("bench")
def translations_command(
    draw: bool = typer.Option(False, help="Draw 20 headlines per language for the queue"),
) -> None:
    """Limits of « à vérifier » from the answers of the queue « Traduction »."""
    from synoesis.eval import translations

    if draw:
        console.print(translations.draw(get_settings()))
    console.print(translations.recalibrate())


if __name__ == "__main__":
    app()
