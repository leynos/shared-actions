"""Integration tests for the dependabot auto-merge reusable workflow."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from .conftest import (
    FIXTURES_DIR,
    ActConfig,
    run_act,
    skip_unless_act,
    skip_unless_workflow_tests,
)

AUTOMERGE_WORKFLOW = (
    Path(__file__).resolve().parents[2] / ".github/workflows/dependabot-automerge.yml"
)


@pytest.fixture
def artefact_dir(tmp_path: Path) -> Path:
    """Return a temporary directory for act artefacts."""
    return tmp_path / "act-artefacts"


@skip_unless_act
@skip_unless_workflow_tests
def test_dependabot_automerge_dry_run(artefact_dir: Path) -> None:
    """Dependabot workflow logs dry-run readiness under act."""
    event_path = FIXTURES_DIR / "pull_request_dependabot.event.json"
    config = ActConfig(artefact_dir=artefact_dir, event_path=event_path)
    code, logs = run_act(
        "test-dependabot-automerge.yml", "pull_request", "automerge", config
    )
    assert code == 0, f"act failed:\n{logs}"
    assert re.search(r"automerge_status=\s*dry-run", logs, flags=re.IGNORECASE), (
        "automerge_status=dry-run not found in logs"
    )
    assert re.search(r"automerge_reason=eligible", logs, flags=re.IGNORECASE), (
        "automerge_reason=eligible not found in logs"
    )


def test_automerge_can_reach_no_environment_or_other_secret() -> None:
    """Keep the called workflow away from a caller's protected secrets.

    Callers run it on ``pull_request_target``, under the default branch's ref,
    so a job that declared an environment would pass a ``main``-only branch
    policy and could read that environment's secrets. The same run must not be
    handed any secret beyond the token it merges with.
    """
    workflow = yaml.safe_load(AUTOMERGE_WORKFLOW.read_text(encoding="utf-8"))
    # YAML 1.1 reads a bare ``on`` key as ``True``; a quoted one stays "on".
    triggers = workflow[True] if True in workflow else workflow["on"]
    call = triggers["workflow_call"]

    assert set(call.get("secrets", {})) <= {"github-token"}, call.get("secrets")
    for name, job in workflow["jobs"].items():
        assert "environment" not in job, f"{name} declares an environment"
        # A called workflow could declare one where this test cannot see it.
        assert "uses" not in job, f"{name} calls another workflow"


def test_caller_supplies_a_number_for_both_triggers() -> None:
    """Only decode dispatch text when the event lacks a numeric PR number."""
    caller_path = AUTOMERGE_WORKFLOW.with_name("dependabot-automerge-caller.yml")
    caller = yaml.safe_load(caller_path.read_text(encoding="utf-8"))
    reusable = yaml.safe_load(AUTOMERGE_WORKFLOW.read_text(encoding="utf-8"))
    key = "pull-request-number"
    dispatch = caller[True]["workflow_dispatch"]["inputs"][key]
    assert dispatch["required"]
    assert dispatch["type"] == "number"
    assert reusable[True]["workflow_call"]["inputs"][key]["type"] == "number"
    assert caller["jobs"]["automerge"]["with"][key] == (
        "${{ github.event.pull_request.number || "
        "fromJSON(github.event.inputs.pull-request-number) }}"
    )
