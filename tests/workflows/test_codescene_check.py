"""Run the composite guards under act without reaching CodeScene or GitHub."""

from __future__ import annotations

import json
import shutil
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

WORKFLOW = "test-codescene-check.yml"
ROOT = Path(__file__).resolve().parents[2]
ACTION = Path(".github/actions/upload-codescene-coverage")


def _stage_fixture(workspace: Path) -> None:
    """Preserve the shipped guards and substitute only external operations."""
    workflows = workspace / ".github/workflows"
    workflows.mkdir(parents=True)
    shutil.copyfile(ROOT / ".github/workflows" / WORKFLOW, workflows / WORKFLOW)
    action = workspace / ACTION
    action.mkdir(parents=True)
    document = yaml.safe_load(
        (ROOT / ACTION / "action.yml").read_text(encoding="utf-8")
    )
    steps = document["runs"]["steps"]
    gate = next(
        i for i, step in enumerate(steps) if step.get("id") == "gate-applicability"
    )
    for index, step in enumerate(steps):
        if "uses" in step:
            del step["uses"]
            del step["with"]
            step["shell"] = "bash"
            step["run"] = "true"
        if "install_cs_coverage.py" in step.get("run", ""):
            step["run"] = "true"
        if index > gate:
            step["run"] = f"echo {index} >> observed-steps\n" + step["run"]
    (action / "action.yml").write_text(yaml.safe_dump(document), encoding="utf-8")
    (workspace / "coverage.xml").write_text("<coverage/>", encoding="utf-8")
    cli = workspace / "cs-coverage"
    cli.write_text('#!/bin/sh\necho "$*" >> observed-checks\n', encoding="utf-8")
    cli.chmod(0o755)


@skip_unless_act
@skip_unless_workflow_tests
@pytest.mark.parametrize("base", ["main", "parent"])
def test_check_applicability(
    base: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stacked pull request stops immediately after the applicability warning."""
    workspace = tmp_path / "workspace"
    _stage_fixture(workspace)
    event = json.loads(
        (FIXTURES_DIR / "pull_request.event.json").read_text(encoding="utf-8")
    )
    event["pull_request"]["base"] = {"ref": base}
    payload = tmp_path / "event.json"
    payload.write_text(json.dumps(event), encoding="utf-8")
    monkeypatch.chdir(workspace)
    config = ActConfig(artefact_dir=tmp_path / "artefacts", event_path=payload)
    code, logs = run_act(WORKFLOW, "pull_request", "offline-check", config)
    assert code == 0, logs
    checks = workspace / "observed-checks"
    if base == "main":
        assert checks.read_text(encoding="utf-8").splitlines() == [
            "check --coverage-files coverage.xml"
        ], logs
    else:
        assert "CodeScene coverage gate skipped" in logs, logs
        assert not (workspace / "observed-steps").exists(), logs
        assert not checks.exists(), logs
