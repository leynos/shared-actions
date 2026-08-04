"""Specify the ``coverage-command`` input of ``run_rust.py``.

The command stands in for ``cargo llvm-cov``. These tests run the script as the
action does, as a child process reading ``INPUT_*`` variables, with a shell
command that writes a report (or fails to), so the contract is exercised at the
boundary callers depend on: the report path and format reach the command, the
percentage is read from what it wrote, a failing or silent command fails the
step, and a cargo-driven input the command would ignore is refused.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import time
import typing as typ
from pathlib import Path

import pytest
import typer
from _coverage_test_support import _load_module
from test_scripts import run_script

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_rust.py"

LCOV_HALF = "SF:src/lib.rs\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n"


def _environment(tmp_path: Path, command: str, **extra: str) -> dict[str, str]:
    """Return the variables the action's Rust step passes to the script."""
    return {
        "INPUT_OUTPUT_PATH": str(tmp_path / "out" / "cov.lcov"),
        "DETECTED_LANG": "rust",
        "DETECTED_FMT": "lcov",
        "DETECTED_CARGO_MANIFEST": "Cargo.toml",
        "INPUT_FEATURES": "",
        "INPUT_WITH_DEFAULT_FEATURES": "true",
        "INPUT_USE_CARGO_NEXTEST": "true",
        "INPUT_COVERAGE_COMMAND": command,
        "GITHUB_OUTPUT": str(tmp_path / "gh.txt"),
        **extra,
    }


def _run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, **extra: str
) -> tuple[int, str, str]:
    """Run the script in *tmp_path* and return its exit code and streams."""
    monkeypatch.chdir(tmp_path)
    return run_script(SCRIPT, _environment(tmp_path, command, **extra))


def test_the_commands_report_is_measured_and_handed_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command writes to ``$GC_COVERAGE_OUTPUT`` and the action reads it."""
    command = (
        'mkdir -p "$(dirname "$GC_COVERAGE_OUTPUT")"; '
        f"printf '%s' '{LCOV_HALF}' > \"$GC_COVERAGE_OUTPUT\""
    )

    code, stdout, stderr = _run(tmp_path, monkeypatch, command)

    assert code == 0, stderr
    assert "Current coverage: 50.00%" in stdout
    outputs = (tmp_path / "gh.txt").read_text(encoding="utf-8")
    assert f"file={tmp_path / 'out' / 'cov.lcov'}" in outputs
    assert "percent=50.00" in outputs


def test_the_command_is_told_the_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``GC_COVERAGE_FORMAT`` names the format the action will read."""
    seen = tmp_path / "format.txt"
    command = (
        f'printf "%s" "$GC_COVERAGE_FORMAT" > {seen}; '
        f"printf '%s' '{LCOV_HALF}' > \"$GC_COVERAGE_OUTPUT\""
    )

    code, _, stderr = _run(tmp_path, monkeypatch, command)

    assert code == 0, stderr
    assert seen.read_text(encoding="utf-8") == "lcov"


def test_a_failing_command_fails_the_step_with_its_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-zero exit is the run's exit, so a ratchet never reads a stale file."""
    code, _, stderr = _run(tmp_path, monkeypatch, "exit 7")

    assert code == 7, stderr
    assert "coverage-command exited with status 7" in stderr, stderr


def test_a_command_that_writes_no_report_fails_the_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Success without a report is an error, not zero coverage."""
    code, _, stderr = _run(tmp_path, monkeypatch, "true")

    assert code == 1, stderr
    assert "left no lcov report" in stderr, stderr


def test_an_empty_report_fails_the_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A zero-byte report is not a measurement."""
    code, _, stderr = _run(tmp_path, monkeypatch, ': > "$GC_COVERAGE_OUTPUT"')

    assert code == 1, stderr
    assert "left no lcov report" in stderr, stderr


def test_a_command_past_the_wait_budget_is_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``cargo-wait-timeout`` bounds the command like the cargo run it replaces."""
    code, _, stderr = _run(
        tmp_path, monkeypatch, "sleep 30", INPUT_CARGO_WAIT_TIMEOUT="1"
    )

    assert code == 1
    assert "ran longer than 1.0s" in stderr


@pytest.mark.parametrize(
    ("extra", "named"),
    [
        pytest.param({"INPUT_FEATURES": "serde"}, "features", id="features"),
        pytest.param({"INPUT_ALL_FEATURES": "true"}, "all-features", id="all-features"),
        pytest.param({"INPUT_ALL_TARGETS": "true"}, "all-targets", id="all-targets"),
        pytest.param({"INPUT_DOCTESTS": "true"}, "doctests", id="doctests"),
        pytest.param(
            {"INPUT_EXTRA_CARGO_ARGS": "--exclude fixture"},
            "extra-cargo-args",
            id="extra-cargo-args",
        ),
        pytest.param({"INPUT_BUILD_ONLY": "true"}, "build-only", id="build-only"),
        pytest.param(
            {
                "INPUT_WITH_CUCUMBER_RS": "true",
                "INPUT_CUCUMBER_RS_FEATURES": "tests/features",
            },
            "with-cucumber-rs",
            id="cucumber",
        ),
        pytest.param(
            {"INPUT_WITH_CUCUMBER_RS": "true"},
            "with-cucumber-rs",
            id="cucumber-without-features",
        ),
    ],
)
def test_a_cargo_driven_input_the_command_would_ignore_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra: dict[str, str],
    named: str,
) -> None:
    """A silently ignored input is a trap, so it fails before anything runs."""
    marker = tmp_path / "ran"

    code, _, stderr = _run(tmp_path, monkeypatch, f"touch {marker}", **extra)

    assert code == 1
    assert named in stderr
    assert not marker.exists()


def test_a_format_the_action_cannot_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The percentage comes from the report, so the format must be readable."""
    code, _, stderr = _run(tmp_path, monkeypatch, "true", DETECTED_FMT="html")

    assert code == 1
    assert "lcov or cobertura" in stderr


def test_the_cobertura_format_is_measured_from_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Cobertura report is read for its line rate."""
    xml = (
        '<?xml version="1.0"?><coverage><packages><package><classes>'
        '<class filename="a.rs"><lines><line number="1" hits="1"/>'
        '<line number="2" hits="1"/><line number="3" hits="0"/>'
        '<line number="4" hits="0"/></lines></class></classes></package>'
        "</packages></coverage>"
    )
    command = f"printf '%s' '{xml}' > \"$GC_COVERAGE_OUTPUT\""

    code, stdout, stderr = _run(
        tmp_path, monkeypatch, command, DETECTED_FMT="cobertura"
    )

    assert code == 0, stderr
    assert "Current coverage: 50.00%" in stdout


def test_a_stale_report_is_not_taken_for_the_commands_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A report left by an earlier run is removed before the command starts."""
    stale = tmp_path / "out" / "cov.lcov"
    stale.parent.mkdir()
    stale.write_text(LCOV_HALF, encoding="utf-8")

    code, _, stderr = _run(tmp_path, monkeypatch, "true")

    assert code == 1, stderr
    assert "left no lcov report" in stderr, stderr
    assert not stale.exists(), "the stale report was left in place"


_STRICT_REPORT = "printf '%s' '' > \"$GC_COVERAGE_OUTPUT\""


@pytest.mark.parametrize(
    ("body", "why"),
    [
        pytest.param("false", "errexit", id="errexit"),
        pytest.param("false | true", "pipefail", id="pipefail"),
        pytest.param('printf "%s" "$UNSET_COVERAGE_VAR"', "nounset", id="nounset"),
    ],
)
def test_the_command_runs_under_a_strict_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, why: str
) -> None:
    """A failing statement stops the command before it can write a report."""
    code, _, stderr = _run(tmp_path, monkeypatch, f"{body}; {_STRICT_REPORT}")

    assert code != 0, f"{why} was not enforced: {stderr}"
    assert "coverage-command exited with status" in stderr, stderr


def test_the_command_runs_in_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step's working directory is the command's, so relative paths hold."""
    seen = tmp_path / "cwd.txt"
    command = (
        f"pwd -P > {shlex.quote(str(seen))}; "
        f"printf '%s' '{LCOV_HALF}' > \"$GC_COVERAGE_OUTPUT\""
    )

    code, _, stderr = _run(tmp_path, monkeypatch, command)

    assert code == 0, stderr
    assert seen.read_text(encoding="utf-8").strip() == str(tmp_path.resolve())


def _separate_group_worker(pid_file: Path) -> str:
    """Return a command whose worker leads a process group of its own."""
    code = (
        "import subprocess, sys; "
        "p = subprocess.Popen(['sleep', '300'], process_group=0); "
        f"open({str(pid_file)!r}, 'w').write(str(p.pid)); "
        "p.wait()"
    )
    return f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX-only")
@pytest.mark.parametrize(
    "placement",
    [
        "same-group",
        pytest.param(
            "own-group",
            marks=pytest.mark.skipif(
                not sys.platform.startswith("linux"),
                reason="only Linux can adopt a worker that left the group",
            ),
        ),
    ],
)
def test_a_timeout_stops_the_commands_descendants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, placement: str
) -> None:
    """The whole process tree goes, including a worker in a group of its own."""
    pid_file = tmp_path / "child.pid"
    quoted = shlex.quote(str(pid_file))
    command = (
        _separate_group_worker(pid_file)
        if placement == "own-group"
        else f"sleep 300 & echo $! > {quoted}; wait"
    )

    started = time.monotonic()
    code, _, stderr = _run(tmp_path, monkeypatch, command, INPUT_CARGO_WAIT_TIMEOUT="2")

    assert code == 1, stderr
    # A survivor holds the inherited streams open, so the run would not return
    # before its own 300 s are up.
    assert time.monotonic() - started < 60, "a descendant held the streams open"
    child = int(pid_file.read_text(encoding="utf-8"))
    # Reaped by init once its parent is gone; a zombie awaiting that is dead.
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if not _is_alive(child):
            return
        time.sleep(0.2)
    pytest.fail(f"descendant {child} survived the timeout: {stderr}")


@pytest.mark.skipif(os.name != "posix", reason="signals are POSIX-only")
def test_a_timeout_lets_the_command_shut_down_on_sigterm_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A command that traps SIGTERM runs its handler before any SIGKILL."""
    marker = tmp_path / "terminated.txt"
    command = (
        f"trap 'echo done > {shlex.quote(str(marker))}; exit 0' TERM; sleep 300 & wait"
    )

    code, _, stderr = _run(tmp_path, monkeypatch, command, INPUT_CARGO_WAIT_TIMEOUT="2")

    assert code == 1, stderr
    assert marker.exists(), f"the TERM handler never ran: {stderr}"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs subreaper")
def test_a_term_ignoring_worker_in_its_own_session_is_killed_after_the_grace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker that leaves the group and ignores SIGTERM does not outlive the run.

    Its parent (the command's shell) dies on SIGTERM, so the worker and its own
    child are orphans no group signal or earlier snapshot reaches; the wrapper
    adopts them, and SIGKILL follows the grace period.
    """
    worker_pid = tmp_path / "worker.pid"
    sleeper_pid = tmp_path / "sleeper.pid"
    inner = (
        f"trap '' TERM; echo $$ > {shlex.quote(str(worker_pid))}; "
        f"sleep 300 & echo $! > {shlex.quote(str(sleeper_pid))}; wait"
    )
    command = f"setsid sh -c {shlex.quote(inner)} & wait"

    started = time.monotonic()
    code, _, stderr = _run(tmp_path, monkeypatch, command, INPUT_CARGO_WAIT_TIMEOUT="2")

    assert code == 1, stderr
    assert time.monotonic() - started < 60, "a survivor held the streams open"
    for pid_file in (worker_pid, sleeper_pid):
        pid = int(pid_file.read_text(encoding="utf-8"))
        deadline = time.monotonic() + 15
        while _is_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not _is_alive(pid), f"{pid_file.name} {pid} survived: {stderr}"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs subreaper")
def test_a_worker_outside_the_group_gets_sigterm_before_sigkill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An adopted worker that left the group runs its TERM handler.

    The group signal cannot reach it, so the wrapper tells it directly.
    """
    marker = tmp_path / "handled.txt"
    handler = f"echo done > {shlex.quote(str(marker))}; exit 0"
    inner = f"trap {shlex.quote(handler)} TERM; sleep 300 & wait"
    command = f"setsid sh -c {shlex.quote(inner)} & wait"

    code, _, stderr = _run(tmp_path, monkeypatch, command, INPUT_CARGO_WAIT_TIMEOUT="2")

    assert code == 1, stderr
    assert marker.exists(), f"the worker was never told to stop: {stderr}"


@pytest.mark.skipif(os.name != "posix", reason="signals are POSIX-only")
def test_a_term_ignoring_worker_in_the_group_is_killed_after_the_leader_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A group member that ignores SIGTERM is killed even once the leader is gone."""
    pid_file = tmp_path / "worker.pid"
    worker = f"trap '' TERM; echo $$ > {shlex.quote(str(pid_file))}; sleep 300"
    command = f"sh -c {shlex.quote(worker)} & sleep 1; kill -TERM $$"

    code, _, stderr = _run(tmp_path, monkeypatch, command, INPUT_CARGO_WAIT_TIMEOUT="1")

    pid = int(pid_file.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 15
    while _is_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _is_alive(pid), f"worker {pid} survived (exit {code}): {stderr}"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs subreaper")
def test_a_worker_started_during_the_grace_period_does_not_survive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A descendant born after the timeout, outside the group, is still killed.

    The leader's TERM handler starts a TERM-ignoring worker in a new session
    with a child of its own, long after any snapshot taken at the timeout. Only
    adoption reaches it once the leader is killed.
    """
    worker_pid = tmp_path / "late-worker.pid"
    sleeper_pid = tmp_path / "late-sleeper.pid"
    inner = (
        f"trap '' TERM; echo $$ > {shlex.quote(str(worker_pid))}; "
        f"sleep 300 & echo $! > {shlex.quote(str(sleeper_pid))}; wait"
    )
    handler = f"setsid sh -c {shlex.quote(inner)} & sleep 300 & wait"
    command = f"trap {shlex.quote(handler)} TERM; sleep 300 & wait"

    code, _, stderr = _run(tmp_path, monkeypatch, command, INPUT_CARGO_WAIT_TIMEOUT="2")

    assert code == 1, stderr
    for pid_file in (worker_pid, sleeper_pid):
        pid = int(pid_file.read_text(encoding="utf-8"))
        deadline = time.monotonic() + 15
        while _is_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not _is_alive(pid), f"{pid_file.name} {pid} survived: {stderr}"


@pytest.mark.skipif(os.name != "posix", reason="signals are POSIX-only")
def test_a_child_still_handling_sigterm_gets_its_grace_after_the_leader_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The SIGKILL clock does not start when the group leader exits.

    The leader dies at once on SIGTERM, but a child in the group takes two
    seconds to run its handler. It must finish, not be killed beside the leader.
    """
    marker = tmp_path / "handled.txt"
    handler = f"sleep 2; echo done > {shlex.quote(str(marker))}; exit 0"
    child = f"trap {shlex.quote(handler)} TERM; sleep 300 & wait"
    command = f"sh -c {shlex.quote(child)} & wait"

    code, _, stderr = _run(tmp_path, monkeypatch, command, INPUT_CARGO_WAIT_TIMEOUT="2")

    assert code == 1, stderr
    assert marker.exists(), f"the child was killed before it finished: {stderr}"


@pytest.mark.skipif(os.name != "posix", reason="signals are POSIX-only")
def test_a_command_killed_by_a_signal_reports_the_shell_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A signal death is 128 plus the signal, as a shell reports it, not -15."""
    code, _, stderr = _run(tmp_path, monkeypatch, "kill -TERM $$")

    assert code == 143, stderr
    assert "exited with status 143" in stderr, stderr


def _is_alive(pid: int) -> bool:
    """Return whether *pid* names a running process (a zombie is not running)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    if not Path("/proc/self/stat").exists():
        return True  # no procfs to tell a zombie apart; the probe said it exists
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except FileNotFoundError:
        return False  # reaped between the probe and the read
    # The state follows the parenthesised command name.
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


@pytest.fixture
def coverage_command(monkeypatch: pytest.MonkeyPatch) -> typ.Any:  # noqa: ANN401
    """Return the ``_coverage_command`` module, loaded fresh."""
    return _load_module(monkeypatch, "_coverage_command")


def _leader(command: str) -> subprocess.Popen[bytes]:
    """Start *command* as the leader of a group of its own, like the wrapper."""
    return subprocess.Popen(  # noqa: S603 - a fixed shell, a test's own command
        ["/bin/sh", "-c", command],
        start_new_session=True,
    )


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs /proc")
def test_the_leader_stays_unreaped_while_its_group_is_signalled(
    coverage_command: typ.Any,  # noqa: ANN401
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The group ID is never signalled after the leader's PID could be recycled.

    The leader exits on SIGTERM at once; a TERM-ignoring member keeps the group
    alive. Every ``killpg`` must find the leader still unreaped, so its PID, the
    group's ID, cannot have passed to a stranger.
    """
    proc = _leader("(trap '' TERM; sleep 300) & trap 'exit 0' TERM; wait")
    time.sleep(0.5)  # let the shell start its member and install the trap
    seen: list[int | None] = []
    real_killpg = os.killpg

    def spy(pgid: int, sig: int) -> None:
        """Record whether the leader is still unreaped, then signal."""
        seen.append(0 if Path(f"/proc/{proc.pid}").exists() else None)
        real_killpg(pgid, sig)

    monkeypatch.setattr(coverage_command.os, "killpg", spy)
    monkeypatch.setattr(coverage_command, "_TERM_GRACE", 1.0)

    coverage_command._stop_tree(proc)

    assert len(seen) >= 2, "expected a TERM and a KILL to the group"
    assert all(code == 0 for code in seen), f"leader reaped before a signal: {seen}"
    assert proc.returncode is not None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs /proc")
def test_the_process_table_is_read_without_starting_a_helper(
    coverage_command: typ.Any,  # noqa: ANN401
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On Linux no ``ps`` runs, so no reaped helper can appear as a stale PID."""

    def forbidden() -> None:
        """Fail the test: ``ps`` must not be used where ``/proc`` is."""
        pytest.fail("the process table was read through ps")

    monkeypatch.setattr(coverage_command, "_ps_table", forbidden)
    proc = _leader("exit 0")
    time.sleep(0.3)  # the leader exits and stays a zombie, unreaped

    done = coverage_command._sweep(
        proc,
        coverage_command._kill_adopted,
        set(),
    )

    assert done, "an exited leader with no members should be a finished tree"
    proc.wait()


@pytest.mark.skipif(os.name != "posix", reason="signals are POSIX-only")
def test_a_group_member_gets_its_grace_when_no_subreaper_is_available(
    tmp_path: Path,
    coverage_command: typ.Any,  # noqa: ANN401
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without adoption the leader exiting does not cut a member's grace short."""
    marker = tmp_path / "handled.txt"
    handler = f"sleep 2; echo done > {shlex.quote(str(marker))}; exit 0"
    member = f"trap {shlex.quote(handler)} TERM; sleep 300 & wait"
    monkeypatch.setattr(coverage_command, "_become_subreaper", lambda: False)
    monkeypatch.setenv("INPUT_CARGO_WAIT_TIMEOUT", "1")

    with pytest.raises(typer.Exit):
        coverage_command.run_command(
            f"sh -c {shlex.quote(member)} & wait",
            tmp_path / "cov.lcov",
            "lcov",
            env=dict(os.environ),
        )

    assert marker.exists(), "the member was killed before its handler finished"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs /proc")
def test_a_forgotten_child_can_be_told_again_if_its_pid_is_reused(
    coverage_command: typ.Any,  # noqa: ANN401
) -> None:
    """A PID noted as told, once no longer a child, is dropped from the record."""
    proc = _leader("exit 0")
    time.sleep(0.3)
    told = {2_000_000_000}

    coverage_command._sweep(proc, coverage_command._term_adopted, told)

    assert told == set()
    proc.wait()
