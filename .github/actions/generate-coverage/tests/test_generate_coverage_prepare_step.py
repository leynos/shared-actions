"""Run the ``Prepare nested builds`` step through its manifest boundary.

``prepare-command`` exists so a nested build that waits for a compile slot is
paid for before the measured run, and is not charged to the ``cargo-wait-timeout``
watchdog that bounds that run. These tests start from the value a caller
supplies and run the step's shipped Bash fragment, so the boundary covered is
input to command to exit status: the manifest that moved the command into the
``rust`` step, wrapped it in a timer, or interpolated it into the script text
would fail here.

The step's ``if:`` condition is dropped from the copy that runs, because the
harness parses only an omitted condition, a leading ``failure()``, or a single
``==``. Empty input is therefore exercised as what it is when the step does
run: an empty command that succeeds and does nothing.

Run with the rest of the suite via ``make test``.
"""

from __future__ import annotations

import time
import typing as typ
from pathlib import Path

import yaml
from shared_actions_conftest import REQUIRES_UV

from composite_fragments import (
    ActionContext,
    FragmentEnvironment,
    LifecycleResult,
    ambient_env,
    bash_path,
    require_posix_host,
    run_lifecycle,
)

pytestmark = REQUIRES_UV

ACTION_DIR = Path(__file__).resolve().parents[1]
STEP_NAME = "Prepare nested builds"

require_posix_host()


def _manifest() -> dict[str, typ.Any]:
    """Return the parsed ``action.yml``."""
    return yaml.safe_load((ACTION_DIR / "action.yml").read_text(encoding="utf-8"))


def _prepare_step() -> dict[str, typ.Any]:
    """Return the manifest's single prepare step."""
    steps = _manifest()["runs"]["steps"]
    matches = [step for step in steps if step.get("name") == STEP_NAME]
    assert len(matches) == 1, f"expected exactly one {STEP_NAME!r} step"
    return matches[0]


def _run(
    tmp_path: Path, command: str, *, extra_env: dict[str, str] | None = None
) -> LifecycleResult:
    """Run the manifest's prepare step with *command* as the caller's input."""
    declared = _manifest()["inputs"]
    inputs = {name: str(spec.get("default", "")) for name, spec in declared.items()}
    inputs["prepare-command"] = command
    context = ActionContext(
        inputs=inputs,
        runner_os="Linux",
        runner_arch="X64",
        action_path=bash_path(ACTION_DIR),
    )
    step = dict(_prepare_step())
    step.pop("if", None)
    base_env = {
        key: value
        for key, value in ambient_env().items()
        if not key.startswith("INPUT_")
    }
    base_env.update(extra_env or {})
    return run_lifecycle(
        [step],
        context,
        FragmentEnvironment(
            base_env=base_env, cwd=tmp_path, output_dir=tmp_path / "out"
        ),
    )


def test_an_empty_command_succeeds_and_does_nothing(tmp_path: Path) -> None:
    """The step is skipped for the default input; if it ran, it would be inert."""
    result = _run(tmp_path, "")

    assert result.returncode == 0, result.stderr


def test_the_command_runs_in_the_step_directory_and_sees_the_job_environment(
    tmp_path: Path,
) -> None:
    """The command gets the working directory and variables the caller has."""
    result = _run(
        tmp_path,
        'printf "%s %s" "$PWD" "$PREPARE_PROBE" > seen.txt',
        extra_env={"PREPARE_PROBE": "job-value"},
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "seen.txt").read_text(
        encoding="utf-8"
    ) == f"{tmp_path.resolve()} job-value"


def test_the_command_sees_the_jobs_path_unchanged(tmp_path: Path) -> None:
    """No wrapper may put its own environment in front of the job's ``PATH``."""
    result = _run(
        tmp_path,
        'printf "%s" "$PATH" > path.txt',
        extra_env={"PATH": "/prepare/probe:/usr/bin:/bin"},
    )

    assert result.returncode == 0, result.stderr
    seen = (tmp_path / "path.txt").read_text(encoding="utf-8")
    assert seen.split(":")[0] == "/prepare/probe", seen


def test_a_failing_command_fails_the_step_with_its_status(tmp_path: Path) -> None:
    """A failed warm-up must not let the coverage run start on a cold tree."""
    result = _run(tmp_path, "exit 7")

    assert result.returncode == 7, result.stderr


def test_a_failure_part_way_through_stops_the_command(tmp_path: Path) -> None:
    """``-e`` and ``pipefail`` apply, so a failed first stage is not masked."""
    result = _run(tmp_path, "false | cat; touch reached.txt")

    assert result.returncode != 0
    assert not (tmp_path / "reached.txt").exists()


def test_a_command_with_shell_metacharacters_is_run_as_the_callers_command(
    tmp_path: Path,
) -> None:
    """The input reaches Bash through ``env``, so quoting in it is its own."""
    result = _run(tmp_path, "printf '%s' \"a b\" > quoted.txt")

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "quoted.txt").read_text(encoding="utf-8") == "a b"


def test_a_prepare_step_is_not_counted_against_the_cargo_wait_timeout(
    tmp_path: Path,
) -> None:
    """A prepare command outlasting ``cargo-wait-timeout`` finishes, uncut.

    The budget is one second in both spellings the action reads, and the
    command runs for longer. Were the step charged to the watchdog it would be
    stopped and fail; it must instead complete and leave its marker.
    """
    started = time.monotonic()

    result = _run(
        tmp_path,
        "sleep 3; touch finished.txt",
        extra_env={
            "INPUT_CARGO_WAIT_TIMEOUT": "1",
            "RUN_RUST_CARGO_WAIT_TIMEOUT": "1",
        },
    )

    assert time.monotonic() - started >= 3, "the command did not run to its end"
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "finished.txt").is_file()
