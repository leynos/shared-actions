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
from pathlib import Path

import typer
from _cargo_runner import _resolve_wait_timeout
from plumbum import local

if typ.TYPE_CHECKING:
    import collections.abc as cabc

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
    def extra_cargo_args(self) -> cabc.Sequence[str]:
        """Return the extra Cargo arguments parsed from the input."""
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
            ("extra-cargo-args", bool(selection.extra_cargo_args)),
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
    """Send *sig* to *proc*'s process group, if any member is left.

    The group ID is the leader's PID. While the leader stays unreaped (a zombie
    at worst) that PID cannot be recycled, so the group cannot be a stranger's.
    """
    # macOS answers a group holding only a zombie leader with EPERM, not ESRCH.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, sig)


class _Entry(typ.NamedTuple):
    """One row of the process table."""

    pid: int
    ppid: int
    pgid: int
    zombie: bool


def _proc_table() -> list[_Entry] | None:
    """Read the process table from ``/proc``, or ``None`` where it is absent.

    Reading files starts no process, so the table never lists a helper of its
    own that has already been reaped by the time it is used.
    """
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return None
    rows: list[_Entry] = []
    for entry in entries:
        name = entry.name
        if not name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8")
        except OSError:
            continue  # exited between the listing and the read
        state, ppid, pgid = stat.rsplit(")", 1)[1].split()[:3]
        rows.append(_Entry(int(name), int(ppid), int(pgid), state == "Z"))
    return rows


def _ps_table() -> list[_Entry]:
    """Read the process table with ``ps``, for a platform without ``/proc``."""
    _, text, _ = local["ps"]["-A", "-o", "pid=,ppid=,pgid=,stat="].run(retcode=None)
    rows: list[_Entry] = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) == 4 and all(field.isdigit() for field in fields[:3]):
            pid, ppid, pgid = (int(field) for field in fields[:3])
            rows.append(_Entry(pid, ppid, pgid, fields[3].startswith("Z")))
    return rows


def _term_adopted(proc: subprocess.Popen[bytes], child: _Entry, told: set[int]) -> None:
    """SIGTERM an adopted orphan that left the command's group, once.

    A worker in a session of its own never receives the group signal, so its
    handler runs only if it is told directly. Only an unreaped child of this
    process is signalled, so its PID cannot have been recycled.
    """
    if child.pid in told:
        return
    told.add(child.pid)
    if child.pgid != proc.pid:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(child.pid, signal.SIGTERM)


def _kill_adopted(
    _proc: subprocess.Popen[bytes], child: _Entry, _told: set[int]
) -> None:
    """SIGKILL an adopted child; it is unreaped, so its PID is still its own."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(child.pid, signal.SIGKILL)


def _leader_exited(proc: subprocess.Popen[bytes], rows: list[_Entry]) -> bool:
    """Return whether the leader has exited, judged from *rows*, unreaped.

    An exited leader is a zombie until reaped, and it is reaped only at the end
    of the shutdown, so its PID, which is its group's ID, stays its own while
    the group is signalled. A leader missing from the table was reaped already.
    """
    return all(row.zombie for row in rows if row.pid == proc.pid)


def _group_standing(proc: subprocess.Popen[bytes], rows: list[_Entry]) -> bool:
    """Return whether a live process other than the leader is in its group."""
    return any(
        row.pgid == proc.pid and row.pid != proc.pid and not row.zombie for row in rows
    )


def _visit_children(
    proc: subprocess.Popen[bytes],
    children: list[_Entry],
    act: cabc.Callable[[subprocess.Popen[bytes], _Entry, set[int]], None],
    told: set[int],
) -> bool:
    """Reap the exited children, apply *act* to the live ones, report any live.

    Children are reaped by PID, never by ``waitpid(-1)``, so the leader stays
    unreaped. A PID recorded in *told* that is no longer a child is forgotten,
    so a later process that reuses it is treated as new.
    """
    told.intersection_update(child.pid for child in children)
    live = False
    for child in children:
        if child.zombie:
            with contextlib.suppress(ChildProcessError):
                os.waitpid(child.pid, os.WNOHANG)
        else:
            live = True
            act(proc, child, told)
    return live


def _sweep(
    proc: subprocess.Popen[bytes],
    act: cabc.Callable[[subprocess.Popen[bytes], _Entry, set[int]], None],
    told: set[int],
) -> bool:
    """Run one pass over the tree and return whether it has all gone.

    The tree is gone once the leader has exited and neither a child of this
    process (an adopted orphan, where subreaping worked) nor another member of
    the leader's group is still running.
    """
    exact = _proc_table()
    rows = exact if exact is not None else _ps_table()
    me = os.getpid()
    # Children come only from /proc: a ps listing would include ps itself.
    children = (
        [r for r in exact if r.ppid == me and r.pid != proc.pid]
        if exact is not None
        else []
    )
    live = _visit_children(proc, children, act, told)
    return _leader_exited(proc, rows) and not live and not _group_standing(proc, rows)


def _stop_tree(proc: subprocess.Popen[bytes]) -> None:
    """Stop *proc* and everything it started, then reap it.

    The group gets SIGTERM, so a test runner can shut down and forward the
    signal, and each adopted worker outside the group is told directly. The
    tree then gets `_TERM_GRACE` seconds to exit: the leader exiting early
    does not start the SIGKILL clock for a member still handling the signal.
    After that the group and every adopted child are killed. The leader is
    reaped last, so the group ID stays its own throughout, and nothing is
    signalled by a saved PID: only the group and children not yet reaped.
    """
    if os.name != "posix":
        proc.kill()
        proc.wait()
        return
    _signal_group(proc, signal.SIGTERM)
    told: set[int] = set()
    deadline = time.monotonic() + _TERM_GRACE
    while not _sweep(proc, _term_adopted, told) and time.monotonic() < deadline:
        time.sleep(_POLL_INTERVAL)
    deadline = time.monotonic() + _KILL_GRACE
    while True:
        _signal_group(proc, signal.SIGKILL)
        if _sweep(proc, _kill_adopted, told) or time.monotonic() >= deadline:
            break
        time.sleep(_POLL_INTERVAL)
    proc.poll()  # reap the leader now that nothing depends on its PID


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
