"""`claimgen` command line: generate and inspect the synthetic dataset."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Annotated

import typer

from claimgen.dataset import DEFAULT_AS_OF, GenerationConfig, generate

app = typer.Typer(add_completion=False, help="Synthetic Indian health-insurance claims generator.")


@app.command("generate")
def generate_cmd(
    out: Annotated[Path, typer.Option(help="Output directory")] = Path("data/synthetic"),
    n: Annotated[int, typer.Option(min=12, help="Number of claims")] = 300,
    seed: Annotated[int, typer.Option(help="Random seed (same seed, same dataset)")] = 42,
    as_of: Annotated[
        str, typer.Option(help="Reference date, YYYY-MM-DD")
    ] = DEFAULT_AS_OF.isoformat(),
    fraud_rate: Annotated[float | None, typer.Option(help="Override share of fraud claims")] = None,
    render: Annotated[bool, typer.Option(help="Render PDFs and scans")] = True,
    scan_rate: Annotated[float, typer.Option(min=0, max=1)] = 0.30,
) -> None:
    """Generate claims, ground-truth labels and (optionally) rendered documents."""
    cfg = GenerationConfig(
        n=n,
        seed=seed,
        as_of=date.fromisoformat(as_of),
        fraud_rate=fraud_rate,
        render=render,
        scan_rate=scan_rate,
    )
    manifest = generate(cfg, out)
    typer.echo(json.dumps(manifest, indent=2))


@app.command("summary")
def summary_cmd(
    out: Annotated[Path, typer.Argument(help="Dataset directory")] = Path("data/synthetic"),
) -> None:
    """Print the manifest of an existing dataset."""
    typer.echo((out / "manifest.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    app()
