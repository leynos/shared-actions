"""Contracts for the mutation workflows' environment preflight wiring.

The helper is only worth having if each workflow actually calls it, with the
lane it belongs to, from the relocated workflow checkout, and before the step
that enumerates mutants. Its diagnostics upload must follow the caller's
opt-in and must fail when the directory is absent. The opt-out for an empty
run must reach the scripts that read it.
"""

from __future__ import annotations

import typing as typ

import pytest
from _mutation_workflow_test_support import (
    RELOCATED_DIR_EXPR,
    WORKFLOW_NAMES,
    WORKFLOWS_DIR,
    condition,
    jobs,
    step_names,
    steps,
    workflow,
)

pytestmark = pytest.mark.skipif(
    not all((WORKFLOWS_DIR / name).exists() for name in WORKFLOW_NAMES),
    reason="workflow files not present in this working copy (e.g. inside "
    "mutmut's mutants/ sandbox, which does not copy .github/)",
)


PREFLIGHT_STEP = "Validate mutation environment"
PREFLIGHT_UPLOAD_STEP = "Upload mutation preflight diagnostics"
PREFLIGHT_LANES = {"mutation-mutmut.yml": "mutmut", "mutation-cargo.yml": "cargo"}

#: The caller input naming the project's own interpreter. It must be a caller
#: input rather than the helper interpreter: the native phase judges a declared
#: support range against the interpreter the project runs under.
PREFLIGHT_PROJECT_PYTHON = {
    "mutation-mutmut.yml": "${{ inputs.python-version }}",
    "mutation-cargo.yml": "${{ inputs.project-python }}",
}

#: The exact gate each lane puts on its preflight and on its diagnostics
#: upload, as ``(preflight, upload)``. mutmut detects changes first, so it
#: validates only a diff that exists; cargo validates per shard and has no
#: change-detection step. The upload is unconditional on the preflight result
#: but still follows the caller's opt-in, because a phase envelope is what
#: explains a failed preflight.
PREFLIGHT_CONDITIONS = {
    "mutation-mutmut.yml": (
        "inputs.preflight && steps.detect.outputs.has_changes == 'true'",
        "always() && inputs.preflight && steps.detect.outputs.has_changes == 'true'",
    ),
    "mutation-cargo.yml": ("inputs.preflight", "always() && inputs.preflight"),
}


class TestAllowNoMutants:
    """The opt-out must reach the script, not merely exist.

    An input declared but never passed through would leave the workflow
    looking configurable while every caller got the default, which is the
    failure mode a shape test is for.
    """

    def test_the_workflow_declares_the_opt_out(self) -> None:
        """The caller needs a way to say an empty run is expected."""
        document = workflow("mutation-cargo.yml")
        triggers = typ.cast("dict[str, object]", document.get("on", document.get(True)))
        inputs = typ.cast(
            "dict[str, object]",
            typ.cast("dict[str, object]", triggers["workflow_call"])["inputs"],
        )

        assert "allow-no-mutants" in inputs, (
            "mutation-cargo.yml must expose allow-no-mutants; without it a "
            "caller that legitimately has nothing to mutate cannot say so"
        )
        assert inputs["allow-no-mutants"].get("default") is False, (
            "allow-no-mutants must default to false, or the fail-closed "
            "behaviour is opt-in and the vacuous pass survives"
        )

    def test_the_run_step_passes_the_opt_out_to_the_script(self) -> None:
        """The environment variable the script reads must be set."""
        run_steps = [
            step
            for job in workflow("mutation-cargo.yml")["jobs"].values()
            for step in steps(job)
            if step.get("name") == "Run mutation testing"
        ]
        assert run_steps, "mutation-cargo.yml must have a 'Run mutation testing' step"

        for step in run_steps:
            env = step.get("env") or {}
            assert "INPUT_ALLOW_NO_MUTANTS" in env, (
                "the run step must pass INPUT_ALLOW_NO_MUTANTS; the script "
                "reads the opt-out from the environment and nowhere else"
            )
            assert "inputs.allow-no-mutants" in env["INPUT_ALLOW_NO_MUTANTS"], (
                "INPUT_ALLOW_NO_MUTANTS must carry the caller's input, got "
                f"{env['INPUT_ALLOW_NO_MUTANTS']!r}"
            )

    def test_the_summary_step_also_receives_the_opt_out(self) -> None:
        """The aggregate check lives in the summary job and needs it too.

        An individual empty shard is exempt, so the only place that can
        see an all-empty run is the job holding every shard at once.
        """
        summary_steps = [
            step
            for job in workflow("mutation-cargo.yml")["jobs"].values()
            for step in steps(job)
            if step.get("name") == "Post summary"
        ]
        assert summary_steps, "mutation-cargo.yml must have a 'Post summary' step"

        for step in summary_steps:
            env = step.get("env") or {}
            assert "INPUT_ALLOW_NO_MUTANTS" in env, (
                "the summary step must pass INPUT_ALLOW_NO_MUTANTS, or the "
                "aggregate check cannot honour the caller's opt-out"
            )
            assert "inputs.allow-no-mutants" in env["INPUT_ALLOW_NO_MUTANTS"], (
                "the summary step must pass the caller's input rather than a "
                f"literal, got {env['INPUT_ALLOW_NO_MUTANTS']!r}; a hard-coded "
                f"false would fail an empty aggregate run the caller allowed"
            )


class TestPreflightWiring:
    """The environment preflight must run, and run before the work it guards.

    The helper is only worth having if the workflow actually calls it, with the
    lane it belongs to, from the relocated workflow checkout, and before the
    step that enumerates mutants. An input declared but never passed through
    would leave every caller on the default, which is the failure this class
    exists to catch.
    """

    @pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
    def test_the_workflow_declares_the_opt_in(self, workflow_name: str) -> None:
        """A caller opts in explicitly; the check is not imposed unannounced."""
        document = workflow(workflow_name)
        triggers = typ.cast("dict[str, object]", document.get("on", document.get(True)))
        inputs = typ.cast(
            "dict[str, object]",
            typ.cast("dict[str, object]", triggers["workflow_call"])["inputs"],
        )

        assert "preflight" in inputs, (
            f"{workflow_name} must expose preflight; without it no caller can "
            f"validate its mutation environment"
        )
        assert (
            typ.cast("dict[str, object]", inputs["preflight"]).get("default") is False
        ), (
            "preflight must default to false, or every existing caller starts "
            "running a check it has not declared requirements for"
        )

    @pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
    def test_the_preflight_runs_before_the_mutation_run(
        self, workflow_name: str
    ) -> None:
        """Every job that mutates also validates first, and names its lane."""
        job_map = jobs(workflow_name)
        mutation_jobs = [
            job_name
            for job_name, job in job_map.items()
            if "Run mutation testing" in step_names(steps(job))
        ]
        assert mutation_jobs, f"{workflow_name} never runs mutation testing"
        for job_name in mutation_jobs:
            workflow_steps = steps(job_map[job_name])
            names = step_names(workflow_steps)
            assert PREFLIGHT_STEP in names, (
                f"{workflow_name}:{job_name} mutates without validating the "
                f"environment first; one wired job must not mask this one"
            )
            assert names.index(PREFLIGHT_STEP) < names.index("Run mutation testing"), (
                f"{workflow_name}:{job_name} must validate before enumerating "
                f"mutants, or the failure it exists to prevent has already "
                f"happened"
            )
            step = workflow_steps[names.index(PREFLIGHT_STEP)]
            env = typ.cast("dict[str, object]", step.get("env") or {})
            assert env.get("INPUT_LANE") == PREFLIGHT_LANES[workflow_name], (
                f"{workflow_name}:{job_name} must declare the lane it belongs "
                f"to, got {env.get('INPUT_LANE')!r}"
            )
            assert env.get("WORKFLOW_DIR") == RELOCATED_DIR_EXPR, (
                f"{workflow_name}:{job_name} must read the helper from the "
                f"relocated workflow checkout"
            )
            wanted_python = PREFLIGHT_PROJECT_PYTHON[workflow_name]
            assert env.get("INPUT_PROJECT_PYTHON") == wanted_python, (
                f"{workflow_name}:{job_name} must pass the caller's project "
                f"interpreter ({wanted_python}), got "
                f"{env.get('INPUT_PROJECT_PYTHON')!r}; the native phase cannot "
                f"judge a support range without it"
            )
            assert "mutation_preflight.py" in str(step.get("run")), (
                f"{workflow_name}:{job_name} preflight does not invoke the helper"
            )
            expected, _ = PREFLIGHT_CONDITIONS[workflow_name]
            assert condition(step) == expected, (
                f"{workflow_name}:{job_name} preflight condition must be "
                f"{expected!r}, got {condition(step)!r}; a negated opt-in or a "
                f"step that can never run would leave the check unenforced"
            )

    @pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
    def test_a_failed_preflight_still_publishes_its_diagnostics(
        self, workflow_name: str
    ) -> None:
        """The phase envelope is the artefact that explains a failed preflight."""
        _, expected = PREFLIGHT_CONDITIONS[workflow_name]
        guarded = [
            (job_name, steps(job))
            for job_name, job in jobs(workflow_name).items()
            if PREFLIGHT_STEP in step_names(steps(job))
        ]
        assert guarded, f"{workflow_name} never runs the environment preflight"
        for job_name, job_steps in guarded:
            uploads = [
                step for step in job_steps if step.get("name") == PREFLIGHT_UPLOAD_STEP
            ]
            assert uploads, (
                f"{workflow_name}:{job_name} must upload its own preflight "
                f"diagnostics; an upload in another job cannot explain this "
                f"job's failed preflight"
            )
            for step in uploads:
                step_condition = condition(step)
                assert step_condition == expected, (
                    f"{workflow_name}:{job_name} preflight upload condition must "
                    f"be {expected!r}, got {step_condition!r}; the envelope must "
                    f"survive a failed preflight and stay off when the caller "
                    f"did not opt in"
                )

    @pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
    def test_a_missing_diagnostics_directory_fails_the_upload(
        self, workflow_name: str
    ) -> None:
        """An absent artefact must fail, not pass as nothing to publish."""
        guarded = [
            (job_name, steps(job))
            for job_name, job in jobs(workflow_name).items()
            if PREFLIGHT_STEP in step_names(steps(job))
        ]
        assert guarded, f"{workflow_name} never runs the environment preflight"
        for job_name, job_steps in guarded:
            uploads = [
                step for step in job_steps if step.get("name") == PREFLIGHT_UPLOAD_STEP
            ]
            assert uploads, (
                f"{workflow_name}:{job_name} must upload its preflight diagnostics"
            )
            for step in uploads:
                upload_with = typ.cast("dict[str, object]", step.get("with") or {})
                assert upload_with.get("if-no-files-found") == "error", (
                    f"{workflow_name}:{job_name} must fail when the diagnostics "
                    f"directory is absent, got "
                    f"{upload_with.get('if-no-files-found')!r}; a warning would "
                    f"leave a failed preflight with no evidence and a green upload"
                )
