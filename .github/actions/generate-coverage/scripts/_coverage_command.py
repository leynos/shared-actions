"""Run a caller-supplied coverage command in place of ``cargo llvm-cov``.

Some repositories cannot be measured by a bare ``cargo llvm-cov --workspace``:
their suite excludes crates, composes several passes, or needs a test driver
and per-target compiler flags. They already own a command that produces the
report. This module runs that command and hands its report back to the action,
which keeps its own ratchet, baseline, artefact and hand-over logic.

The contract is deliberately small. The command runs under ``bash`` from the
repository root. It receives the report path in ``GC_COVERAGE_OUTPUT`` and the
format in ``GC_COVERAGE_FORMAT`` (``lcov`` or ``cobertura``), and must leave a
non-empty report of that format at the path. Everything else (crates, passes,
filters, flags, target directories) belongs to the command.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import typing as typ

import typer
from _cargo_runner import _resolve_wait_timeout
from plumbum import local

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

#: Report formats whose percentage the action can read from the file itself.
REPORT_FORMATS: typ.Final = ("lcov", "cobertura")


@dataclasses.dataclass(frozen=True, slots=True)
class Conflicts:
    """The cargo-driven inputs a caller set alongside ``coverage-command``."""

    features: str
    all_features: bool
    all_targets: bool
    doctests: bool
    cucumber_requested: bool
    build_only: bool

    def named(self) -> list[str]:
        """Return the names of the inputs that cannot apply to a command."""
        return [
            name
            for name, is_set in (
                ("features", bool(self.features)),
                ("all-features", self.all_features),
                ("all-targets", self.all_targets),
                ("doctests", self.doctests),
                ("with-cucumber-rs", self.cucumber_requested),
                ("build-only", self.build_only),
            )
            if is_set
        ]


def check_selection(command: str, fmt: str, conflicts: Conflicts) -> None:
    """Refuse inputs a caller-supplied command would silently ignore.

    Raises
    ------
    typer.Exit
        When the format is not one the action reads from the report, or when a
        cargo-driven input is set that the command's own recipe would ignore.
    """
    if not command:
        return
    if fmt not in REPORT_FORMATS:
        typer.echo(
            "::error::coverage-command needs format lcov or cobertura, so the "
            f"action can read the percentage from the report; got {fmt!r}",
            err=True,
        )
        raise typer.Exit(1)
    named = conflicts.named()
    if named:
        typer.echo(
            "::error::coverage-command replaces the cargo llvm-cov run, so "
            f"{', '.join(named)} would be ignored; remove "
            f"{'it' if len(named) == 1 else 'them'} and let the command choose",
            err=True,
        )
        raise typer.Exit(1)


def run_command(
    command: str,
    out: Path,
    fmt: str,
    *,
    env: cabc.Mapping[str, str] | None = None,
) -> None:
    """Run *command* under bash and require a non-empty report at *out*.

    The run shares the cargo watchdog budget (``cargo-wait-timeout``), because
    the command is the instrumented build and test run it stands in for.

    Raises
    ------
    typer.Exit
        When the command fails, exceeds the budget, or leaves no report.
    """
    budget = _resolve_wait_timeout()
    environment = {
        **(os.environ if env is None else env),
        "GC_COVERAGE_OUTPUT": str(out),
        "GC_COVERAGE_FORMAT": fmt,
    }
    typer.echo("Running the caller-supplied coverage command")
    # Inherit the job's streams, so the command's output is the step's output.
    # plumbum's stub hides that the handle is a `subprocess.Popen`, whose
    # `wait` takes the timeout this needs.
    proc = typ.cast(
        "subprocess.Popen[bytes]",
        local["bash"]["-euo", "pipefail", "-c", command].popen(
            stdin=None, stdout=None, stderr=None, env=environment
        ),
    )
    try:
        status = proc.wait(timeout=budget)
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        proc.wait()
        typer.echo(
            f"::error::coverage-command ran longer than {budget}s "
            "(cargo-wait-timeout) and was stopped",
            err=True,
        )
        raise typer.Exit(1) from exc
    if status != 0:
        typer.echo(
            f"::error::coverage-command exited with status {status}",
            err=True,
        )
        raise typer.Exit(status)
    if not out.is_file() or out.stat().st_size == 0:
        typer.echo(
            f"::error::coverage-command left no {fmt} report at {out}; write it "
            "to $GC_COVERAGE_OUTPUT",
            err=True,
        )
        raise typer.Exit(1)
