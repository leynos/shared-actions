"""Exercise both mutation workflows' deadline checks before provisioning."""

from __future__ import annotations

import shutil
import subprocess

import pytest
from _mutation_workflow_test_support import (
    WORKFLOW_NAMES,
    WORKFLOWS_DIR,
    jobs,
    load_workflow,
    steps,
)

pytestmark = pytest.mark.skipif(
    not WORKFLOWS_DIR.exists(), reason="workflow files absent from mutation sandbox"
)


@pytest.mark.parametrize("workflow", WORKFLOW_NAMES)
@pytest.mark.parametrize(
    "budget", ["0", "-1", "1.5", "NaN", "301", "360", "361", "1", "300"]
)
def test_worker_budget(workflow: str, budget: str) -> None:
    """Only whole-minute budgets with setup and reporting headroom may run."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("Bash is required for the Linux runner script")
    job_map = jobs(workflow)
    ceiling = job_map["mutants"]["timeout-minutes"]
    assert ceiling == 360
    first = steps(job_map.get("detect", job_map["mutants"]))[0]
    assert first["env"] == {"WORK_MINUTES": "${{ inputs.timeout-minutes }}"}
    script = first["run"]
    assert isinstance(script, str)
    result = subprocess.run(  # noqa: S603, TID251 - exercise local workflow logic.
        [bash, "-c", script],
        env={"WORK_MINUTES": budget},
        capture_output=True,
        text=True,
        check=False,
    )
    if budget in {"1", "300"}:
        assert result.returncode == 0
    else:
        assert result.returncode == 1
        assert budget in result.stdout
        assert "360-minute job" in result.stdout


@pytest.mark.parametrize("workflow", WORKFLOW_NAMES)
def test_default_preserves_headroom(workflow: str) -> None:
    """A changed default must preserve the same hour of shared headroom."""
    document = load_workflow(WORKFLOWS_DIR / workflow)
    assert isinstance(document, dict)
    triggers = document.get("on", document.get(True))
    default = triggers["workflow_call"]["inputs"]["timeout-minutes"]["default"]
    assert type(default) is int
    assert 1 <= default <= 300
