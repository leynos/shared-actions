"""Contracts on this repository's own job declarations.

A job names one source for its runner, a calibration workflow starts only by
hand, and no step condition names a runner label. Which label a job selects is
not asserted here: Concordat's `ubicloud-runner-toggle` rule reads the
workflows for the `UBICLOUD_RUNNERS` switch.
"""

from __future__ import annotations

import pytest

from . import _workflow_reading as reading


def _triggers(name: str) -> set[str]:
    """Return the event names the workflow *name* is triggered by."""
    on = reading.workflow_document_on(reading.load_workflow(name))
    match on:
        case dict():
            return set(on)
        case list():
            return set(on)
        case str():
            return {on}
        case _:
            return set()


class TestJobDeclaresExactlyOneRunnerSource:
    """A job either calls a reusable workflow or names its own runner."""

    @pytest.mark.parametrize(("workflow", "job_id"), reading.all_jobs())
    def test_a_job_either_calls_a_workflow_or_names_a_runner(
        self, workflow: str, job_id: str
    ) -> None:
        """A job declares `uses` or `runs-on`, never both and never neither.

        Reading the two fields independently would accept a job carrying
        both, where the runner label is decoration and the reusable
        workflow decides where the work lands.
        """
        job = dict(reading.jobs(workflow))[job_id]
        has_uses = "uses" in job
        has_runs_on = "runs-on" in job
        assert has_uses != has_runs_on, (
            f"{reading.identifier(workflow, job_id)} declares "
            f"uses={has_uses} and runs-on={has_runs_on}; exactly one is required"
        )


class TestCalibrationLanes:
    """A calibration job spends paid minutes, so only a person starts it."""

    @pytest.mark.parametrize(
        ("workflow", "job_id"), sorted(reading.CALIBRATION_JOBS), ids=reading.identifier
    )
    def test_a_calibration_workflow_is_dispatch_only(
        self, workflow: str, job_id: str
    ) -> None:
        """The workflow declares `workflow_dispatch` and no other trigger."""
        assert job_id in dict(reading.jobs(workflow)), (
            f"{reading.identifier(workflow, job_id)} is a calibration job but "
            "no such job exists; delete the entry"
        )
        assert _triggers(workflow) == {"workflow_dispatch"}, (
            f"{workflow} spends paid runner minutes on every shape it "
            f"compares, so it must be dispatch-only, not {sorted(_triggers(workflow))}"
        )


class TestStepConditionsAvoidRunnerLabels:
    """A step selects a platform by `runner.os`, never by a runner label."""

    @pytest.mark.parametrize(("workflow", "job_id"), reading.runner_job_ids())
    def test_no_step_condition_names_a_runner_label(
        self, workflow: str, job_id: str
    ) -> None:
        """A step selects a platform by `runner.os`, never by a runner label.

        Before this rule, fourteen conditions in `ci.yml` read
        `matrix.os == 'ubuntu-latest'`, so changing the label silently
        switched off every lint, spelling and diagram check on the only leg
        that ran them. The job would have stayed green while doing almost
        nothing. `runner.os` says what the condition means.
        """
        job = dict(reading.jobs(workflow))[job_id]
        recognized = reading.RECOGNIZED_LINUX_LABELS | reading.RECOGNIZED_OTHER_LABELS
        offenders = [
            (step.get("name", "<unnamed>"), condition)
            for step in job.get("steps") or []
            if isinstance(condition := str(step.get("if", "")), str)
            for label in recognized
            if reading.label_token(label).search(condition)
        ]
        assert not offenders, (
            f"{reading.identifier(workflow, job_id)} has step conditions "
            f"naming a runner label: {offenders}; compare `runner.os` instead"
        )
