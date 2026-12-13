"""A coverage lane may be skipped only by the config-only classifier, with a shim.

The lane-hardening clause keeps a pull-request coverage lane impossible to
skip. One gate is allowed: the lane job's whole condition is the classifier's
`!cancelled() && needs.changes.outputs.config-only != 'true'`, and a shim job
runs in the opposite case under the same check names. These cases hold the
three outcomes that matter: the pair passes, a near-miss condition fails, and
a missing or drifting shim fails.
"""

from __future__ import annotations

import pytest
from contract_fixtures import PULL_REQUEST_LANE, parse_tree
from cv005_contracts.hardening import lane_hardening_violations

LANE_GATE = "!cancelled() && needs.changes.outputs.config-only != 'true'"
SHIM_GATE = "!cancelled() && needs.changes.outputs.config-only == 'true'"

CHANGES_JOB = (
    "  changes:\n"
    "    runs-on: ubuntu-latest\n"
    "    outputs:\n"
    "      config-only: ${{ steps.classify.outputs.config-only }}\n"
    "    steps:\n"
    "      - id: classify\n"
    '        run: echo config-only=false >> "$GITHUB_OUTPUT"\n'
)


def _shim(*, condition: str = SHIM_GATE, name: str = "build-test") -> str:
    """Return a shim job that publishes the lane's check name on a gate."""
    return (
        "  build-test-config-only:\n"
        f"    name: {name}\n"
        "    needs: changes\n"
        f"    if: ${{{{ {condition} }}}}\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - run: echo skipped\n"
    )


def _workflow(*, lane_condition: str = LANE_GATE, shim: str | None) -> str:
    """Return the fixture lane gated by a condition, with an optional shim."""
    text = PULL_REQUEST_LANE.replace(
        "jobs:\n  build-test:\n    runs-on: ubuntu-latest\n",
        "jobs:\n"
        + CHANGES_JOB
        + "  build-test:\n"
        + "    needs: changes\n"
        + f"    if: ${{{{ {lane_condition} }}}}\n"
        + "    runs-on: ubuntu-latest\n",
        1,
    )
    assert text != PULL_REQUEST_LANE, "the fixture lane header changed"
    return text + (shim or "")


def _findings(text: str) -> list[str]:
    """Return the lane-hardening findings for a one-workflow tree."""
    return lane_hardening_violations({"ci.yml": parse_tree({"ci.yml": text})["ci.yml"]})


def test_a_gated_lane_with_its_shim_is_accepted() -> None:
    """The classifier gate and a same-named shim satisfy the clause."""
    assert _findings(_workflow(shim=_shim())) == []


@pytest.mark.parametrize(
    "condition",
    [
        "!cancelled() && needs.changes.outputs.config-only != 'false'",
        "needs.changes.outputs.config-only != 'true'",
        f"{LANE_GATE} && github.actor != 'x'",
        "!cancelled() && needs.other.outputs.config-only != 'true'",
        "always() && needs.changes.outputs.config-only != 'true'",
    ],
)
def test_a_near_miss_condition_still_fails(condition: str) -> None:
    """Only the exact classifier gate is allowed on the lane job."""
    found = _findings(_workflow(lane_condition=condition, shim=_shim()))
    assert any("may carry only the pull-request guard" in item for item in found), found


def test_a_gated_lane_without_a_shim_fails() -> None:
    """Skipping the lane with no shim would strand its required contexts."""
    found = _findings(_workflow(shim=None))
    assert any("may carry only the pull-request guard" in item for item in found), found


@pytest.mark.parametrize(
    "shim",
    [
        _shim(name="build-test (renamed)"),
        _shim(condition="!cancelled() && needs.changes.outputs.config-only != 'true'"),
        _shim(condition="needs.changes.outputs.config-only == 'true'"),
    ],
    ids=["names-drift", "same-side-as-lane", "no-cancelled-guard"],
)
def test_a_shim_that_cannot_replace_the_lane_fails(shim: str) -> None:
    """The shim must run in the opposite case and publish the lane's names."""
    found = _findings(_workflow(shim=shim))
    assert any("may carry only the pull-request guard" in item for item in found), found
