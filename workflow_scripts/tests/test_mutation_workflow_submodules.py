"""Contracts for the caller checkout in the mutation-cargo workflow.

The workflow checks out the caller repository in the ``detect`` job and in
every ``mutants`` shard. A caller that vendors a build-graph dependency as a
git submodule needs those checkouts to populate it, so both forward the
``submodules`` input to ``actions/checkout`` (issue #363).
"""

from __future__ import annotations

import typing as typ

import pytest
from _mutation_workflow_test_support import (
    WORKFLOW_NAMES,
    WORKFLOWS_DIR,
    jobs,
    load_workflow,
    steps,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


CALLER_CHECKOUT_STEP = "Checkout caller repository"
SUBMODULES_EXPR = "${{ inputs.submodules }}"

pytestmark = pytest.mark.skipif(
    not all((WORKFLOWS_DIR / name).exists() for name in WORKFLOW_NAMES),
    reason="workflow files not present in this working copy (e.g. inside "
    "mutmut's mutants/ sandbox, which does not copy .github/)",
)


def _workflow_call_inputs(workflow_name: str) -> dict[str, dict[str, object]]:
    """Return a workflow's ``workflow_call`` inputs mapping."""
    document = typ.cast(
        "dict[str, object]", load_workflow(WORKFLOWS_DIR / workflow_name)
    )
    # PyYAML applies YAML 1.1, where an unquoted `on:` key parses as True.
    triggers = typ.cast("dict[str, object]", document.get("on", document.get(True)))
    call = typ.cast("dict[str, object]", triggers["workflow_call"])
    inputs = typ.cast("dict[str, dict[str, object]]", call["inputs"])
    assert isinstance(inputs, dict), f"{workflow_name} must declare inputs"
    return inputs


def test_a_duplicate_submodules_key_is_refused(tmp_path: Path) -> None:
    """The shared loader refuses two declarations of the same input."""
    path = tmp_path / "duplicate.yml"
    path.write_text(
        "on:\n"
        "  workflow_call:\n"
        "    inputs:\n"
        "      submodules:\n"
        "        type: string\n"
        "      submodules:\n"
        "        type: string\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate key"):
        load_workflow(path)


def test_mutation_cargo_declares_submodules_input() -> None:
    """The submodules input is an opt-in string defaulting to ``"false"``.

    ``recursive`` has to remain expressible, so the input is a string rather
    than a boolean. The default must stay the string ``"false"``: a ``true``
    default would start checking out submodules for every existing caller.
    """
    inputs = _workflow_call_inputs("mutation-cargo.yml")
    declaration = inputs.get("submodules")
    assert isinstance(declaration, dict), (
        "mutation-cargo.yml must declare a submodules input"
    )
    assert declaration.get("type") == "string", (
        "submodules must be a string so 'recursive' is accepted"
    )
    assert declaration.get("default") == "false", (
        "submodules default must stay the string 'false' so the input is opt-in"
    )


def test_caller_checkout_forwards_submodules_input() -> None:
    """Every caller checkout in mutation-cargo forwards the submodules input.

    A caller that vendors a build-graph dependency as a git submodule (a
    Cargo path dependency under ``third_party/``, say) needs the submodule
    directory populated for the unmutated baseline to build. The checkout
    defaults to no submodules, so each ``Checkout caller repository`` step
    must forward the ``submodules`` input to ``actions/checkout`` (issue
    #363).
    """
    checkouts = [
        (job_name, step)
        for job_name, job in jobs("mutation-cargo.yml").items()
        for step in steps(job)
        if step.get("name") == CALLER_CHECKOUT_STEP
    ]
    assert checkouts, "mutation-cargo.yml must check out the caller repository"
    expected_jobs = {"detect", "mutants"}
    actual_jobs = {job_name for job_name, _ in checkouts}
    assert actual_jobs == expected_jobs, (
        "mutation-cargo.yml caller checkouts must appear in exactly the detect "
        f"and mutants jobs, got {sorted(actual_jobs)!r}"
    )
    for job_name, step in checkouts:
        uses = step.get("uses")
        assert isinstance(uses, str), (
            f"mutation-cargo.yml:{job_name} caller checkout must set `uses`"
        )
        assert uses.startswith("actions/checkout@"), (
            f"mutation-cargo.yml:{job_name} caller checkout must use actions/checkout"
        )
        params = step.get("with")
        assert isinstance(params, dict), (
            f"mutation-cargo.yml:{job_name} caller checkout must set `with`"
        )
        assert params.get("submodules") == SUBMODULES_EXPR, (
            f"mutation-cargo.yml:{job_name} caller checkout must forward "
            f"the submodules input (issue #363), got "
            f"{params.get('submodules')!r}"
        )
