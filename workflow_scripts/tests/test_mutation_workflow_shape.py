"""Shape tests for the mutation-testing reusable workflows.

The workflows check out their own source into ``workflow-src/`` inside
the caller's workspace. Left there, the checkout pollutes the tree
under test: callers with tree-scanning hygiene tests (manifest sweeps,
file inventories, lint-everything globs) fail their unmutated baseline
on every real run (issue #343). These tests parse both workflows with
PyYAML and pin the corrective invariant: every job that checks out the
workflow repository must relocate it to ``$RUNNER_TEMP`` before any
step consumes it, and every ``WORKFLOW_DIR`` consumer must read the
relocated path.

The environment preflight, the Setup Rust pin, and the caller checkout
inputs have their own sibling modules; this module stays on the
workflow-source relocation responsibility.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import sysconfig
import typing as typ

import pytest
from _mutation_workflow_test_support import (
    CHECKOUT_PATH,
    CHECKOUT_STEP,
    RELOCATE_STEP,
    RELOCATED_DIR_EXPR,
    WORKFLOW_NAMES,
    WORKFLOWS_DIR,
    jobs,
    step_names,
    steps,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

LOCAL_WORKFLOW_SRC_PREFIX = "./workflow-src/"

pytestmark = pytest.mark.skipif(
    not all((WORKFLOWS_DIR / name).exists() for name in WORKFLOW_NAMES),
    reason="workflow files not present in this working copy (e.g. inside "
    "mutmut's mutants/ sandbox, which does not copy .github/)",
)


@pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
def test_no_step_references_a_relocated_workflow_src_action(
    workflow_name: str,
) -> None:
    """No step invokes a composite action through the relocated checkout.

    A workspace-relative ``uses: ./workflow-src/...`` reference breaks at
    job teardown: the Actions runtime re-resolves the local action's
    ``action.yml`` from that path when running its post hook, but the
    "Relocate workflow source" step has by then moved ``workflow-src`` to
    ``$RUNNER_TEMP``. The post step fails to find the definition and reddens
    an otherwise green run (issue #365). Composite actions with post hooks
    must instead be referenced remotely (pinned by SHA); the runner
    materialises those under its managed ``_actions`` directory, outside the
    caller's workspace and surviving teardown. The checkout root counts too,
    because ``uses: ./workflow-src`` is valid when that directory holds an
    ``action.yml``.
    """
    for job_name, job in jobs(workflow_name).items():
        for step in steps(job):
            uses = step.get("uses")
            if not isinstance(uses, str):
                continue
            local_action = uses == CHECKOUT_PATH or uses.startswith(
                LOCAL_WORKFLOW_SRC_PREFIX
            )
            assert not local_action, (
                f"{workflow_name}:{job_name} step {step.get('name')!r} "
                f"references {uses!r}; a workspace-relative workflow-src "
                f"action path breaks its post hook once workflow-src is "
                f"relocated to $RUNNER_TEMP (issue #365). Reference the "
                f"action remotely, pinned by SHA, instead."
            )
    return


@pytest.mark.skipif(sys.platform != "linux", reason="Linux loader contract")
@pytest.mark.parametrize("existing", ["", "/prior/lib"])
def test_mutants_job_exposes_libpython_before_running(
    tmp_path: Path, existing: str
) -> None:
    """The actual export must prepend Python's library directory for PyO3."""
    workflow_steps = steps(jobs("mutation-cargo.yml")["mutants"])
    names = step_names(workflow_steps)
    index = names.index("Expose libpython for PyO3 test binaries")
    assert names.index("Setup uv") < index < names.index("Run mutation testing")
    script = workflow_steps[index]["run"]
    assert isinstance(script, str)
    bash = shutil.which("bash")
    assert bash
    (tmp_path / "python3").symlink_to(sys.executable)
    env_file = tmp_path / "github_env"
    subprocess.run(  # noqa: S603, TID251 - exercise the local workflow step.
        [bash, "-c", script],
        cwd=tmp_path,
        env={
            "GITHUB_ENV": str(env_file),
            "LD_LIBRARY_PATH": existing,
            "PATH": str(tmp_path),
        },
        check=True,
    )
    suffix = f":{existing}" if existing else ""
    libdir = sysconfig.get_config_var("LIBDIR")
    assert env_file.read_text(encoding="utf-8") == (
        f"LD_LIBRARY_PATH={libdir}{suffix}\n"
    )


@pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
def test_every_workflow_checkout_is_followed_by_relocation(
    workflow_name: str,
) -> None:
    """Each job checking out workflow-src relocates it out of the workspace."""
    for job_name, job in jobs(workflow_name).items():
        workflow_steps = steps(job)
        names = step_names(workflow_steps)
        if CHECKOUT_STEP not in names:
            continue
        assert RELOCATE_STEP in names, (
            f"{workflow_name}:{job_name} checks out the workflow repository "
            f"but never relocates it; the checkout pollutes the caller's "
            f"tree during mutation runs (issue #343)"
        )
        assert names.index(RELOCATE_STEP) > names.index(CHECKOUT_STEP), (
            f"{workflow_name}:{job_name} must relocate workflow-src after "
            f"checking it out"
        )
        relocate = workflow_steps[names.index(RELOCATE_STEP)]
        run = relocate.get("run")
        assert isinstance(run, str), (
            f"{workflow_name}:{job_name} relocation step must have a run block"
        )
        assert '"${RUNNER_TEMP}/workflow-src"' in run, (
            f"{workflow_name}:{job_name} relocation must move workflow-src "
            f"to $RUNNER_TEMP, outside the caller's workspace"
        )


@pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
def test_workflow_dir_consumers_read_the_relocated_path(
    workflow_name: str,
) -> None:
    """Steps after relocation take WORKFLOW_DIR from the relocation output."""
    for job_name, job in jobs(workflow_name).items():
        workflow_steps = steps(job)
        names = step_names(workflow_steps)
        if RELOCATE_STEP not in names:
            continue
        relocate_index = names.index(RELOCATE_STEP)
        consumers = [
            (step.get("name"), typ.cast("dict[str, object]", step.get("env", {})))
            for step in workflow_steps[relocate_index + 1 :]
            if isinstance(step.get("env"), dict) and "WORKFLOW_DIR" in step["env"]
        ]
        assert consumers, (
            f"{workflow_name}:{job_name} relocates workflow-src but no later "
            f"step consumes WORKFLOW_DIR; the relocation step is vestigial"
        )
        for step_name, env in consumers:
            assert env["WORKFLOW_DIR"] == RELOCATED_DIR_EXPR, (
                f"{workflow_name}:{job_name} step {step_name!r} must take "
                f"WORKFLOW_DIR from the relocation step's output, got "
                f"{env['WORKFLOW_DIR']!r}"
            )
