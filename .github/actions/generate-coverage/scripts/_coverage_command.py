"""Run a caller-supplied coverage command in place of ``cargo llvm-cov``.

Some repositories cannot be measured by a bare ``cargo llvm-cov --workspace``:
their suite excludes crates, composes several passes, or needs a test driver
and per-target compiler flags. They already own a command that produces the
report. This module runs that command and hands its report back to the action,
which keeps its own ratchet, baseline, artefact and hand-over logic.

The contract is deliberately small. The command runs under ``bash`` from the
step's working directory, which is the checkout root unless the caller changes
it. It receives the report path in ``GC_COVERAGE_OUTPUT`` and the format in
``GC_COVERAGE_FORMAT`` (``lcov`` or ``cobertura``), and must leave a non-empty
report of that format at the path. Everything else (crates, passes, filters,
flags, target directories) belongs to the command.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import signal
import subprocess
import sys
import time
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


#: Seconds a stopped command gets to shut down on SIGTERM before SIGKILL.
_TERM_GRACE: typ.Final = 10.0

#: Seconds to keep reaping after SIGKILL before giving up on a straggler.
_KILL_GRACE: typ.Final = 5.0

#: Seconds between reaping passes while waiting for the tree to exit.
_POLL_INTERVAL: typ.Final = 0.05

#: ``prctl`` option that makes this process adopt its orphaned descendants.
_PR_SET_CHILD_SUBREAPER: typ.Final = 36


def _become_subreaper() -> bool:
    """Adopt orphaned descendants, so the whole tree stays reachable.

    A worker that starts its own session (nextest does for its tests) leaves
    the command's process group, and its parent may exit before it does.
    Reparented to init it could no longer be found or reaped. As a child
    subreaper this process receives every such orphan as its own child, which
    is the one kind of process whose identity it can prove: an unreaped child
    cannot have had its PID reused. Linux only; elsewhere, or if the call is
    refused, the group signal is the cover and ``False`` is returned.
    """
    if not sys.platform.startswith("linux"):
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def _signal_group(proc: subprocess.Popen[bytes], sig: int) -> None:
    """Send *sig* to *proc*'s process group, if any member is left."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, sig)


def _own_children() -> list[int]:
    """Return the unreaped children of this process, found in the process table.

    Only children are returned: a PID listed with this process as its parent
    and not yet reaped cannot have been recycled, so it is safe to signal.
    """
    _, table, _ = local["ps"]["-A", "-o", "pid=,ppid="].run(retcode=None)
    me = os.getpid()
    rows = (line.split() for line in table.splitlines())
    return [
        int(pid)
        for pid, ppid in (row for row in rows if len(row) == 2)
        if pid.isdigit() and ppid.isdigit() and int(ppid) == me
    ]


def _reap(
    proc: subprocess.Popen[bytes],
    deadline: float,
    on_pass: cabc.Callable[[], None] | None = None,
) -> bool:
    """Reap every child that has exited, until none is left or *deadline* passes.

    The command's own leader is reaped through *proc*, so its exit status is
    kept; every other child (an adopted orphan) is reaped directly. *on_pass*
    runs once per pass, so a caller can reach orphans adopted along the way.
    Returns whether no child of this process remains.
    """
    while True:
        proc.poll()
        try:
            os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return True
        if time.monotonic() >= deadline:
            return False
        if on_pass is not None:
            on_pass()
        time.sleep(_POLL_INTERVAL)


def _term_adopted(proc: subprocess.Popen[bytes], told: set[int]) -> None:
    """SIGTERM each adopted orphan outside the command's group, once.

    A worker that left the group (``setsid``) never receives the group signal,
    so its handler would not run unless it is told directly. Only unreaped
    children of this process are signalled, so no PID can have been recycled.
    """
    for pid in _own_children():
        if pid == proc.pid or pid in told:
            continue
        told.add(pid)
        try:
            if os.getpgid(pid) != proc.pid:
                os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            continue


def _kill_stragglers(proc: subprocess.Popen[bytes]) -> None:
    """SIGKILL the group and every child still standing, until none is left.

    Killing a child reparents its own children to this process, so the sweep
    repeats, one pass per poll interval, until no child of ours remains or the
    grace runs out. A pass never waits longer than that interval, so a chain of
    nested workers is peeled one level per pass, not one level per second.
    """
    deadline = time.monotonic() + _KILL_GRACE
    while True:
        _signal_group(proc, signal.SIGKILL)
        for pid in _own_children():
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)
        if _reap(proc, 0.0) or time.monotonic() >= deadline:
            return
        time.sleep(_POLL_INTERVAL)


def _stop_tree(proc: subprocess.Popen[bytes]) -> None:
    """Stop *proc* and everything it started, then reap it.

    The group gets SIGTERM, so a test runner can shut down and forward the
    signal. Every process then gets `_TERM_GRACE` seconds to exit, not only the
    group leader: the leader exiting early does not start the SIGKILL clock for
    a child still handling the signal. After that the group and every adopted
    orphan are killed and reaped. Nothing is signalled by a saved PID: only the
    group, and children this process has not yet reaped. An adopted worker
    outside the group is sent SIGTERM directly, since the group signal misses it.
    """
    if os.name != "posix":
        proc.kill()
        proc.wait()
        return
    _signal_group(proc, signal.SIGTERM)
    told: set[int] = set()
    _reap(
        proc,
        time.monotonic() + _TERM_GRACE,
        lambda: _term_adopted(proc, told),
    )
    # Even with no child left to reap (no subreaper on this platform, so
    # orphans were never adopted), a member of the group may still stand.
    _kill_stragglers(proc)
    proc.poll()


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
    _become_subreaper()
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
    if status < 0:
        # Killed by a signal: report it as a shell does, 128 plus the signal,
        # because a negative status would reach the job as a wrapped byte.
        status = 128 - status
    if status != 0:
        typer.echo(
            f"::error::coverage-command exited with status {status}",
            err=True,
        )
        raise typer.Exit(status)
    _require_report(out, fmt)
