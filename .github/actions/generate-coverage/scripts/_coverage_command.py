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

import contextlib
import os
import signal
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


class _SelectionLike(typ.Protocol):
    """The cargo-driven choices of the run, as ``run_rust`` resolves them.

    Read-only members, because the resolved selections are frozen.
    """

    @property
    def features(self) -> str:
        """Return the Cargo features requested."""
        ...

    @property
    def all_features(self) -> bool:
        """Return whether every feature was requested."""
        ...

    @property
    def all_targets(self) -> bool:
        """Return whether every target was requested."""
        ...

    @property
    def doctests(self) -> bool:
        """Return whether doc tests were requested."""
        ...

    @property
    def build_only(self) -> bool:
        """Return whether only the instrumented build was requested."""
        ...


class _CucumberLike(typ.Protocol):
    """Whether cucumber.rs was switched on."""

    @property
    def enabled(self) -> bool:
        """Return whether the cucumber input is on."""
        ...


def _named_conflicts(selection: _SelectionLike, cucumber: _CucumberLike) -> list[str]:
    """Return the names of the inputs that cannot apply to a command.

    An enabled cucumber input counts even with no feature path: the command
    would ignore the switch all the same.
    """
    return [
        name
        for name, is_set in (
            ("features", bool(selection.features)),
            ("all-features", selection.all_features),
            ("all-targets", selection.all_targets),
            ("doctests", selection.doctests),
            ("with-cucumber-rs", cucumber.enabled),
            ("build-only", selection.build_only),
        )
        if is_set
    ]


def command_for(
    env: cabc.Mapping[str, str],
    fmt: str,
    selection: _SelectionLike,
    cucumber: _CucumberLike,
) -> str:
    """Return the caller's coverage command, or ``""`` for the built-in run.

    Raises
    ------
    typer.Exit
        When a command is set but the format is not one the action reads, or a
        cargo-driven input is set that the command would silently ignore.
    """
    command = env.get("INPUT_COVERAGE_COMMAND", "").strip()
    if not command:
        return ""
    if fmt not in REPORT_FORMATS:
        typer.echo(
            "::error::coverage-command needs format lcov or cobertura, so the "
            f"action can read the percentage from the report; got {fmt!r}",
            err=True,
        )
        raise typer.Exit(1)
    named = _named_conflicts(selection, cucumber)
    if named:
        typer.echo(
            "::error::coverage-command replaces the cargo llvm-cov run, so "
            f"{', '.join(named)} would be ignored; remove "
            f"{'it' if len(named) == 1 else 'them'} and let the command choose",
            err=True,
        )
        raise typer.Exit(1)
    return command


def _stop_tree(proc: subprocess.Popen[bytes]) -> None:
    """Kill *proc* and, on POSIX, every process in its group, then reap it."""
    if os.name == "posix":
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    else:
        proc.kill()
    proc.wait()


def _wait_within(proc: subprocess.Popen[bytes], budget: float) -> int:
    """Return the exit status of *proc*, stopping its tree past *budget* seconds.

    Raises
    ------
    typer.Exit
        When the command overruns the budget.
    """
    try:
        return proc.wait(timeout=budget)
    except subprocess.TimeoutExpired as exc:
        _stop_tree(proc)
        typer.echo(
            f"::error::coverage-command ran longer than {budget}s "
            "(cargo-wait-timeout) and was stopped",
            err=True,
        )
        raise typer.Exit(1) from exc


def _require_report(out: Path, fmt: str) -> None:
    """Fail unless *out* is a non-empty file the command left behind."""
    if not out.is_file() or out.stat().st_size == 0:
        typer.echo(
            f"::error::coverage-command left no {fmt} report at {out}; write it "
            "to $GC_COVERAGE_OUTPUT",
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
    # A report left by an earlier run must not pass for this run's output.
    out.unlink(missing_ok=True)
    typer.echo("Running the caller-supplied coverage command")
    # Inherit the job's streams, so the command's output is the step's output.
    # A POSIX child leads its own process group so a timeout can stop the whole
    # tree (make, cargo, test binaries), not only the shell. plumbum's stub
    # hides that the handle is a `subprocess.Popen`, whose `wait` takes the
    # timeout this needs.
    proc = typ.cast(
        "subprocess.Popen[bytes]",
        local["bash"]["-euo", "pipefail", "-c", command].popen(
            stdin=None,
            stdout=None,
            stderr=None,
            env=environment,
            start_new_session=os.name == "posix",
        ),
    )
    status = _wait_within(proc, budget)
    if status != 0:
        typer.echo(
            f"::error::coverage-command exited with status {status}",
            err=True,
        )
        raise typer.Exit(status)
    _require_report(out, fmt)
