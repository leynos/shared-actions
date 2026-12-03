"""Specify the ``prepare-command`` input and ``run_prepare.py``.

The prepare step exists so a nested build that waits for a compile slot is paid
for before the measured run, and is not charged to the ``cargo-wait-timeout``
watchdog that bounds that run. These tests run the script as the action does,
as a child process reading ``INPUT_*`` variables, and check what callers depend
on: an empty command does nothing, the command runs from the working directory
with the job's environment, its exit status is the step's, and a command that
outlasts ``cargo-wait-timeout`` is not stopped by it.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from test_scripts import run_script

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_prepare.py"


def _run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, **extra: str
) -> tuple[int, str, str]:
    """Run the script in *tmp_path* with *command* as the input."""
    monkeypatch.chdir(tmp_path)
    return run_script(SCRIPT, {"INPUT_PREPARE_COMMAND": command, **extra})


@pytest.mark.parametrize("command", ["", "   ", "\n\t"])
def test_an_empty_command_runs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    """The default input costs nothing and leaves no trace."""
    code, stdout, stderr = _run(tmp_path, monkeypatch, command)

    assert code == 0, stderr
    assert "prepare command" not in stdout
    assert list(tmp_path.iterdir()) == []


def test_the_command_runs_from_the_working_directory_in_the_job_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command sees the step's directory and the caller's variables."""
    command = 'printf "%s %s" "$PWD" "$PREPARE_PROBE" > seen.txt'

    code, stdout, stderr = _run(
        tmp_path, monkeypatch, command, PREPARE_PROBE="job-value"
    )

    assert code == 0, stderr
    assert "Running the caller-supplied prepare command" in stdout
    seen = (tmp_path / "seen.txt").read_text(encoding="utf-8")
    assert seen == f"{tmp_path.resolve()} job-value"


def test_a_failing_command_fails_the_step_with_its_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed warm-up must not let the coverage run start on a cold tree."""
    code, _, stderr = _run(tmp_path, monkeypatch, "exit 7")

    assert code == 7, stderr
    assert "prepare-command exited with status 7" in stderr, stderr


def test_a_failure_part_way_through_stops_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``bash -e`` and ``pipefail`` apply, so a failed first stage is not masked."""
    code, _, stderr = _run(tmp_path, monkeypatch, "false | cat; touch reached.txt")

    assert code == 1, stderr
    assert not (tmp_path / "reached.txt").exists()


def test_a_prepare_step_is_not_counted_against_the_cargo_wait_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A prepare command outlasting ``cargo-wait-timeout`` finishes, uncut.

    The budget is one second in both spellings the action reads, and the
    command runs for longer. Were the step charged to the watchdog it would be
    stopped and fail; it must instead complete and leave its marker.
    """
    started = time.monotonic()

    code, _, stderr = _run(
        tmp_path,
        monkeypatch,
        "sleep 3; touch finished.txt",
        INPUT_CARGO_WAIT_TIMEOUT="1",
        RUN_RUST_CARGO_WAIT_TIMEOUT="1",
    )

    assert time.monotonic() - started >= 3, "the command did not run to its end"
    assert code == 0, stderr
    assert (tmp_path / "finished.txt").is_file()
