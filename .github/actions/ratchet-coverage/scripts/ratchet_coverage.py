#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["plumbum", "typer"]
# ///
"""Compare current coverage with baseline and update if needed.

A baseline at or below the ratchet floor is a strict ratchet: any drop fails
and the baseline follows the current figure. A baseline above the floor only
requires the current figure to reach the floor; the baseline tracks the current
figure, with a warning when it drops by more than one point. A floor of 0
switches the floor off, leaving the strict ratchet for every baseline.
"""

from __future__ import annotations

import sys
from pathlib import Path

import typer

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
import coverage_ratchet

# Default ratchet floor, in percent. Zero disables the floor.
DEFAULT_RATCHET_FLOOR = "85"


BASELINE_FILE_OPT = typer.Option(
    Path(".coverage-baseline"), envvar="INPUT_BASELINE_FILE"
)
CURRENT_OPT = typer.Option(..., envvar="CURRENT_PERCENT")
FLOOR_OPT = typer.Option(DEFAULT_RATCHET_FLOOR, envvar="INPUT_RATCHET_FLOOR")
LANGUAGE_OPT = typer.Option("", envvar="INPUT_LANGUAGE")


def main(
    baseline_file: Path = BASELINE_FILE_OPT,
    *,
    current: float = CURRENT_OPT,
    floor: str = FLOOR_OPT,
    language: str = LANGUAGE_OPT,
) -> None:
    """Compare ``current`` coverage with the stored baseline and update it."""
    try:
        floor_value = coverage_ratchet.validate_floor(floor)
        baseline = round(coverage_ratchet.read_baseline(baseline_file), 2)
        current = round(coverage_ratchet.validate_current(current), 2)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    decision = coverage_ratchet.decide(current, baseline, floor_value, strict=True)
    typer.echo(f"Current coverage: {current}%")
    typer.echo(f"Baseline coverage: {baseline}%")
    typer.echo(f"Ratchet floor: {floor_value:g}%")

    if not decision.passed:
        typer.echo("Coverage decreased", err=True)
        raise typer.Exit(code=1)

    if decision.warn:
        label = f" ({language})" if language else ""
        typer.echo(
            f"::warning title=Coverage dropped{label}::coverage fell from "
            f"{baseline}% to {current}%, still at or above the {floor_value:g}% floor"
        )

    if decision.write:
        baseline_file.parent.mkdir(parents=True, exist_ok=True)
        baseline_file.write_text(f"{current:.2f}")


if __name__ == "__main__":
    typer.run(main)
