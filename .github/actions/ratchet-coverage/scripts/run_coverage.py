#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["plumbum", "typer"]
# ///
"""Run ``cargo llvm-cov`` and output the coverage percentage."""

from __future__ import annotations

import shlex
import sys
import tempfile
from pathlib import Path

import typer
from plumbum.cmd import cargo
from plumbum.commands.processes import ProcessExecutionError

_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / ".github/actions/generate-coverage/scripts"))
from _coverage_counts import read_llvm_summary

from cmd_utils_importer import import_cmd_utils

cmd_utils = import_cmd_utils()


_REPORT_OPTIONS = frozenset(
    {
        "--json",
        "--lcov",
        "--cobertura",
        "--codecov",
        "--text",
        "--html",
        "--open",
        "--output-dir",
        "--output-path",
        "--summary-only",
        "--no-report",
    }
)


def _extra_args(args: str) -> list[str]:
    """Reserve report options before the test argument separator."""
    try:
        extra = shlex.split(args)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    for argument in extra:
        if argument == "--":
            break
        if argument.partition("=")[0] in _REPORT_OPTIONS:
            message = f"report option is reserved: {argument.partition('=')[0]}"
            raise typer.BadParameter(message)
    return extra


def _measure(args: str, report: Path) -> str:
    """Run one measurement, reserving the export destination and format."""
    extra = _extra_args(args)
    cmd = cargo[
        "llvm-cov", "--json", "--summary-only", "--output-path", str(report), *extra
    ]
    try:
        outcome = cmd_utils.run_cmd(cmd, method="run")
    except ProcessExecutionError as exc:  # Should not happen but guard anyway
        result = cmd_utils.process_error_to_run_result(exc)
    else:
        result = cmd_utils.coerce_run_result(outcome)
    if result.returncode != 0:
        typer.echo(
            f"cargo llvm-cov failed with code {result.returncode}: {result.stderr}",
            err=True,
        )
        raise typer.Exit(code=result.returncode)
    typer.echo(result.stdout)
    try:
        return read_llvm_summary(report)
    except (OSError, ValueError) as exc:
        typer.echo(f"Invalid cargo-llvm-cov summary: {exc}", err=True)
        raise typer.Exit(1) from exc


ARGS_OPT = typer.Option("", envvar="INPUT_ARGS")
OUTPUT_OPT = typer.Option(..., envvar="GITHUB_OUTPUT")


def main(
    *,
    args: str = ARGS_OPT,
    github_output: Path = OUTPUT_OPT,
) -> None:
    """Run ``cargo llvm-cov`` and write the percent value to ``GITHUB_OUTPUT``."""
    with tempfile.TemporaryDirectory() as directory:
        percent = _measure(args, Path(directory) / "summary.json")
    typer.echo(f"Line coverage: {percent}%")
    with github_output.open("a") as fh:
        fh.write(f"percent={percent}\n")


if __name__ == "__main__":
    typer.run(main)
