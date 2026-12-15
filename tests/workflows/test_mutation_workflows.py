"""Integration tests for the mutation-testing reusable workflows.

These tests exercise the mutation workflow under act. Scheduled runs take
the change-detection skip path; dispatch fixtures reach the mdtablefix setup
to verify install, opt-out and installer-failure behavior, then stop before
mutation execution.
"""

from __future__ import annotations

import json
import re
import typing as typ

import pytest

from .conftest import (
    FIXTURES_DIR,
    ActConfig,
    run_act,
    skip_unless_act,
    skip_unless_workflow_tests,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def artefact_dir(tmp_path: Path) -> Path:
    """Return a temporary directory for act artefacts."""
    return tmp_path / "act-artefacts"


def _workflow_dispatch_event(
    tmp_path: Path, mode: str, *, submodules: str = "false"
) -> Path:
    """Write a workflow-dispatch event selecting the installer and checkout modes."""
    event_path = tmp_path / f"{mode}-{submodules}.event.json"
    event_path.write_text(
        json.dumps(
            {
                "inputs": {
                    "act-mdtablefix-mode": mode,
                    "act-submodules-mode": submodules,
                }
            }
        ),
        encoding="utf-8",
    )
    return event_path


def _run_mutation_workflow(
    artefact_dir: Path,
    workflow: str,
    event_name: str,
    event_path: Path,
    *,
    timeout: int = 300,
) -> tuple[int, str]:
    """Run a mutation workflow with the supplied event fixture.

    ``timeout`` is raised for the cases whose in-container ``uv sync`` and
    install run past the harness default.
    """
    config = ActConfig(
        artefact_dir=artefact_dir, event_path=event_path, timeout=timeout
    )
    return run_act(workflow, event_name, "mutation", config)


def _assert_mutation_did_not_start(logs: str) -> None:
    """Check that act never executed the mutation command."""
    assert "cargo mutants" not in logs, "mutation execution started before the sentinel"


@skip_unless_act
@skip_unless_workflow_tests
@pytest.mark.parametrize(
    ("workflow", "mutation_command"),
    [
        pytest.param("test-mutation-cargo.yml", "cargo mutants", id="cargo-mutants"),
        pytest.param("test-mutation-mutmut.yml", "mutmut run", id="mutmut"),
    ],
)
def test_mutation_schedule_takes_skip_path(
    artefact_dir: Path, workflow: str, mutation_command: str
) -> None:
    """Scheduled mutation workflows without changes skip cleanly."""
    event_path = FIXTURES_DIR / "schedule.event.json"
    code, logs = _run_mutation_workflow(artefact_dir, workflow, "schedule", event_path)
    assert code == 0, f"act failed:\n{logs}"
    assert re.search(r"mutation_detect_has_changes=\s*False", logs), (
        "detection did not report has_changes=False"
    )
    assert not re.search(re.escape(mutation_command), logs), (
        f"{mutation_command} should not start on the skip path"
    )


@skip_unless_act
@skip_unless_workflow_tests
def test_mutation_cargo_installs_mdtablefix_before_setup(
    artefact_dir: Path, tmp_path: Path
) -> None:
    """The opt-in installer exposes its binary to caller setup commands."""
    event_path = _workflow_dispatch_event(tmp_path, "install")
    code, logs = _run_mutation_workflow(
        artefact_dir, "test-mutation-cargo.yml", "workflow_dispatch", event_path
    )
    assert code != 0, f"the setup sentinel should stop act before mutation:\n{logs}"
    assert "mdtablefix 0.6.1" in logs, f"installer output missing:\n{logs}"
    assert "act-test-stop-after-mdtablefix" in logs, f"setup did not run:\n{logs}"
    _assert_mutation_did_not_start(logs)


@skip_unless_act
@skip_unless_workflow_tests
def test_mutation_cargo_opt_out_does_not_install_mdtablefix(
    artefact_dir: Path, tmp_path: Path
) -> None:
    """The default opt-out leaves mdtablefix absent from the runner PATH."""
    event_path = _workflow_dispatch_event(tmp_path, "skip")
    code, logs = _run_mutation_workflow(
        artefact_dir, "test-mutation-cargo.yml", "workflow_dispatch", event_path
    )
    assert code != 0, f"the setup sentinel should stop act before mutation:\n{logs}"
    assert "act-test-mdtablefix-absent" in logs, f"tool was present:\n{logs}"
    assert "mdtablefix 0.6.1" not in logs, f"opt-out installed mdtablefix:\n{logs}"
    _assert_mutation_did_not_start(logs)


@skip_unless_act
@skip_unless_workflow_tests
def test_mutation_cargo_propagates_mdtablefix_validation_failure(
    artefact_dir: Path, tmp_path: Path
) -> None:
    """A bad forwarded checksum fails the installer before caller setup."""
    event_path = _workflow_dispatch_event(tmp_path, "invalid-digest")
    code, logs = _run_mutation_workflow(
        artefact_dir, "test-mutation-cargo.yml", "workflow_dispatch", event_path
    )
    assert code != 0, f"invalid installer input should fail act:\n{logs}"
    assert "sha256 must be empty or 64 hexadecimal digits" in logs, (
        f"installer validation failure missing:\n{logs}"
    )
    assert "act-test-setup-ran-after-installer-failure" not in logs, (
        f"caller setup ran after installer failure:\n{logs}"
    )


@skip_unless_act
@skip_unless_workflow_tests
def test_mutation_cargo_accepts_submodules_input(
    artefact_dir: Path, tmp_path: Path
) -> None:
    """A recursive submodules request reaches the mutants job's setup.

    Act bind-mounts this checkout, so ``actions/checkout`` cannot clone a real
    submodule here. This case exercises the workflow-call boundary only: the
    input is accepted and both caller checkouts proceed. Forwarding itself is
    proved by the shape contract in ``test_mutation_workflow_submodules.py``;
    the populated submodule and the baseline build remain a caller-canary
    check.
    """
    event_path = _workflow_dispatch_event(tmp_path, "skip", submodules="recursive")
    code, logs = _run_mutation_workflow(
        artefact_dir, "test-mutation-cargo.yml", "workflow_dispatch", event_path
    )
    assert code != 0, f"the setup sentinel should stop act before mutation:\n{logs}"
    assert "act-test-mdtablefix-absent" in logs, f"setup did not run:\n{logs}"
    _assert_mutation_did_not_start(logs)


def _mutmut_dispatch_event(tmp_path: Path, mode: str) -> Path:
    """Write a mutmut workflow-dispatch event selecting the setup mode."""
    event_path = tmp_path / f"mutmut-{mode}.event.json"
    event_path.write_text(
        json.dumps({"inputs": {"act-setup-mode": mode}}),
        encoding="utf-8",
    )
    return event_path


@skip_unless_act
@skip_unless_workflow_tests
def test_mutation_mutmut_installs_prerequisites_before_setup(
    artefact_dir: Path, tmp_path: Path
) -> None:
    """Both opt-in installs expose makeutil and the pinned mutmut to a later step.

    The setup hook runs after ``Install makeutil`` and ``Prepare mutation
    library path``, so a later step that sees the parser on PATH and can
    ``import mutmut`` proves both installs reached the environment the baseline
    uses. The hook then stops act before any mutant is enumerated.
    """
    event_path = _mutmut_dispatch_event(tmp_path, "install")
    code, logs = _run_mutation_workflow(
        artefact_dir,
        "test-mutation-mutmut.yml",
        "workflow_dispatch",
        event_path,
        timeout=900,
    )
    assert code != 0, f"the setup sentinel should stop act before mutation:\n{logs}"
    assert re.search(r"makeutil-version:\d+\.\d+\.\d+", logs), (
        f"the parser did not resolve to a version:\n{logs}"
    )
    assert re.search(r"mutmut-import:\d", logs), (
        f"a nested python did not import the pinned mutmut:\n{logs}"
    )
    assert "pythonpath-has-library:yes" in logs, (
        f"PYTHONPATH did not carry the prepared library:\n{logs}"
    )
    assert "act-test-stop-before-mutation" in logs, f"setup did not run:\n{logs}"
    assert not re.search(r"mutmut run", logs), (
        f"mutation execution started before the sentinel:\n{logs}"
    )


@skip_unless_act
@skip_unless_workflow_tests
def test_mutation_mutmut_defaults_leave_prerequisites_off(
    artefact_dir: Path, tmp_path: Path
) -> None:
    """The default route never runs the prepare step.

    The setup hook confirms the opt-out route ran; because act can reuse a
    container whose ``GITHUB_ENV`` still carries a prior case's ``PYTHONPATH``,
    this asserts the structural fact that ``Prepare mutation library path`` did
    not execute, which is the input's actual effect.
    """
    event_path = _mutmut_dispatch_event(tmp_path, "skip")
    code, logs = _run_mutation_workflow(
        artefact_dir, "test-mutation-mutmut.yml", "workflow_dispatch", event_path
    )
    assert code != 0, f"the setup sentinel should stop act before mutation:\n{logs}"
    assert "act-test-defaults-unchanged" in logs, f"setup did not run:\n{logs}"
    assert "Run Main Prepare mutation library path" not in logs, (
        f"the prepare step ran though prepare-environment defaulted off:\n{logs}"
    )
    assert "Run Main Install makeutil" not in logs, (
        f"the parser install ran though install-makeutil defaulted off:\n{logs}"
    )
    assert not re.search(r"mutmut run", logs)
