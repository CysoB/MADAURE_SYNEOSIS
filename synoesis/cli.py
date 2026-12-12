"""`synoesis` maintenance command line."""

from __future__ import annotations

import typer

from synoesis.doctor import doctor

app = typer.Typer(help="SYNOESIS maintenance commands", no_args_is_help=True)
app.command()(doctor)


@app.callback()
def main() -> None:
    """Keep subcommands even while there is a single one."""
