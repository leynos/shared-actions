"""Verify parsed workflow forwarding for the Cargo-child Rustflags override.

This contract test parses ``.github/workflows/mutation-cargo.yml`` and checks
that ``rustflags`` is a string input with an empty default, forwarded exactly
once as ``INPUT_RUSTFLAGS`` to the step invoking ``mutation_run_cargo.py``.
It uses ``_mapping`` from ``workflow_scripts.tests.mutation_cargo_fixture`` to
narrow the parsed YAML mappings. Its workflow-level check complements the
recording-child probes in ``test_mutation_cargo_rustflags.py``, which exercise
the runner's Rustflags behaviour in a real child process. Workflow-dependent
cases skip when the workflow file is absent from the test sandbox.
"""

from __future__ import annotations

import copy
import pathlib

import pytest
import yaml

from workflow_scripts.tests.mutation_cargo_fixture import _mapping

ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/mutation-cargo.yml"
FORWARD = "${{ inputs.rustflags }}"


def _read_workflow() -> dict[str, object]:
    """Normalize PyYAML's YAML 1.1 boolean interpretation of the on key."""
    parsed = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict), "The workflow document must parse as a mapping"
    if True in parsed:
        parsed["on"] = parsed.pop(True)
    return _mapping(parsed)


def _assert_workflow_contract(workflow: dict[str, object]) -> None:
    """Check the declared input and its sole binding to the real helper step."""
    triggers = _mapping(workflow["on"])
    inputs = _mapping(_mapping(triggers["workflow_call"])["inputs"])
    declared = _mapping(inputs["rustflags"])
    assert declared["type"] == "string", (
        "Rustflags must remain an optional string input"
    )
    assert declared["default"] == "", "Rustflags must preserve the empty default"
    jobs = _mapping(workflow["jobs"])
    bindings = []
    for job in jobs.values():
        steps = _mapping(job).get("steps", [])
        assert isinstance(steps, list), "Workflow job steps must be a list"
        for raw in steps:
            step = _mapping(raw)
            run = step.get("run", "")
            assert isinstance(run, str), "Workflow run bodies must be strings"
            assert FORWARD not in run, (
                "Rustflags expressions must never be interpolated into shell text"
            )
            environment = _mapping(step.get("env", {}))
            if "INPUT_RUSTFLAGS" in environment:
                assert step.get("name") == "Run mutation testing", (
                    "Only the mutation helper step may receive INPUT_RUSTFLAGS"
                )
                assert "mutation_run_cargo.py" in run, (
                    "The binding must target the actual Cargo mutation helper"
                )
                bindings.append(environment["INPUT_RUSTFLAGS"])
            assert FORWARD not in _mapping(step.get("with", {})).values(), (
                "The replacement must not be forwarded through action inputs"
            )
    assert bindings == [FORWARD], (
        "Exactly one mutation helper binding must forward the Rustflags input"
    )


def _mutation_environments(workflow: dict[str, object]) -> list[dict[str, object]]:
    """Find mutable environment mappings for every mutation helper step."""
    environments: list[dict[str, object]] = []
    for job in _mapping(workflow["jobs"]).values():
        steps = _mapping(job).get("steps", [])
        assert isinstance(steps, list), "Workflow job steps must be a list"
        for raw in steps:
            step = _mapping(raw)
            if step.get("name") == "Run mutation testing":
                environments.append(_mapping(step["env"]))
    return environments


class TestWorkflowCarrier:
    """Parsed workflow data carries the replacement without shell interpolation."""

    @pytest.mark.skipif(
        not WORKFLOW.exists(), reason="workflow absent in mutation sandbox"
    )
    def test_declares_and_forwards_the_input(self) -> None:
        """The optional string reaches only the step invoking the helper."""
        _assert_workflow_contract(_read_workflow())

    @pytest.mark.parametrize(
        "replacement", [None, "-D warnings", "${{ inputs.extra-args }}"]
    )
    @pytest.mark.skipif(
        not WORKFLOW.exists(), reason="workflow absent in mutation sandbox"
    )
    def test_workflow_binding_mutations_are_detected(
        self, replacement: str | None
    ) -> None:
        """The same contract rejects missing, literal and wrong-input bindings."""
        workflow = copy.deepcopy(_read_workflow())
        for environment in _mutation_environments(workflow):
            if replacement is None:
                del environment["INPUT_RUSTFLAGS"]
            else:
                environment["INPUT_RUSTFLAGS"] = replacement
        with pytest.raises(AssertionError):
            _assert_workflow_contract(workflow)
