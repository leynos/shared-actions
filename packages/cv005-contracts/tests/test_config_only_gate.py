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

CLASSIFIER = "leynos/shared-actions/.github/actions/config-only-changes@" + "a" * 40
CHANGES_JOB = (
    "  changes:\n"
    "    runs-on: ubuntu-latest\n"
    "    outputs:\n"
    "      config-only: ${{ steps.classify.outputs.config-only }}\n"
    "    steps:\n"
    "      - id: classify\n"
    f"        uses: {CLASSIFIER}\n"
)


def _shim(
    *,
    condition: str = SHIM_GATE,
    name: str = "build-test",
    needs: str = "    needs: changes\n",
    strategy: str = "",
) -> str:
    """Return a shim job that publishes the lane's check name on a gate."""
    return (
        "  build-test-config-only:\n"
        f"    name: {name}\n"
        f"{needs}"
        f"    if: ${{{{ {condition} }}}}\n"
        "    runs-on: ubuntu-latest\n"
        f"{strategy}"
        "    steps:\n"
        "      - run: echo skipped\n"
    )


def _workflow(
    *,
    lane_condition: str = LANE_GATE,
    shim: str | None,
    changes: str = CHANGES_JOB,
    lane_header: str = "",
) -> str:
    """Return the fixture lane gated by a condition, with an optional shim."""
    text = PULL_REQUEST_LANE.replace(
        "jobs:\n  build-test:\n    runs-on: ubuntu-latest\n",
        "jobs:\n"
        + changes
        + "  build-test:\n"
        + lane_header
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
    """Only the exact classifier gate is allowed on the lane job.

    Parameters
    ----------
    condition : str
        A lane condition that is not the classifier gate.
    """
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
        _shim(needs=""),
        _shim(needs="    needs: other\n"),
    ],
    ids=[
        "names-drift",
        "same-side-as-lane",
        "no-cancelled-guard",
        "no-needs",
        "needs-something-else",
    ],
)
def test_a_shim_that_cannot_replace_the_lane_fails(shim: str) -> None:
    """The shim must run in the opposite case and publish the lane's names.

    Parameters
    ----------
    shim : str
        A shim job that differs from the compliant one in one respect.
    """
    found = _findings(_workflow(shim=shim))
    assert any("may carry only the pull-request guard" in item for item in found), found


@pytest.mark.parametrize(
    "changes",
    [
        CHANGES_JOB.replace("${{ steps.classify.outputs.config-only }}", "true"),
        CHANGES_JOB.replace(f"uses: {CLASSIFIER}", "run: echo config-only=true"),
        CHANGES_JOB.replace(CLASSIFIER, "some/other/action@v1"),
        CHANGES_JOB.replace("steps.classify.", "steps.elsewhere."),
        CHANGES_JOB.replace(CLASSIFIER, "./.github/actions/config-only-changes-legacy"),
    ],
    ids=["literal", "unrelated-step", "other-action", "wrong-step", "lookalike-path"],
)
def test_the_output_must_come_from_the_approved_classifier(changes: str) -> None:
    """A `changes` job not wired to the classifier does not earn the exception.

    Parameters
    ----------
    changes : str
        A `changes` job whose output is not the classifier's.
    """
    found = _findings(_workflow(shim=_shim(), changes=changes))
    assert any("may carry only the pull-request guard" in item for item in found), found


AXES = "    strategy:\n      matrix:\n        os: [linux, windows]\n"
NAME = "    name: build-test (${{ matrix.os }})\n"


def _shim_with(strategy: str, name: str = "build-test (${{ matrix.os }})") -> str:
    """Return a shim with a matrix and a templated check name."""
    return _shim(name=name, strategy=strategy)


def test_matrix_axes_are_expanded_on_both_sides() -> None:
    """A lane and a shim with the same axes publish the same names."""
    found = _findings(_workflow(lane_header=NAME + AXES, shim=_shim_with(AXES)))
    assert found == []


@pytest.mark.parametrize(
    "shim_strategy",
    [
        "    strategy:\n      matrix:\n        os: [linux]\n",
        (
            "    strategy:\n      matrix:\n        os: [linux, windows]\n"
            "        exclude:\n          - os: windows\n"
        ),
        "    strategy:\n      matrix:\n        include:\n          - os: linux\n",
    ],
    ids=["missing-cell", "excluded-cell", "include-only-subset"],
)
def test_a_shim_missing_a_matrix_cell_fails(shim_strategy: str) -> None:
    """A shim that omits one of the lane's cells would strand that context.

    Parameters
    ----------
    shim_strategy : str
        A shim matrix that expands to fewer cells than the lane's.
    """
    found = _findings(
        _workflow(lane_header=NAME + AXES, shim=_shim_with(shim_strategy))
    )
    assert any("may carry only the pull-request guard" in item for item in found), found


def test_include_rows_and_index_syntax_resolve() -> None:
    """Include-only matrices and `matrix['key']` references expand and compare."""
    include = (
        "    strategy:\n      matrix:\n        include:\n"
        "          - os: linux\n          - os: windows\n"
    )
    shim = _shim_with(include, name="build-test (${{ matrix['os'] }})")
    found = _findings(_workflow(lane_header=NAME + AXES, shim=shim))
    assert found == []


def test_a_name_that_cannot_be_resolved_fails_closed() -> None:
    """An unresolved expression is not compared as if it were a name."""
    unresolved = "    name: build-test (${{ matrix.missing }})\n"
    found = _findings(
        _workflow(
            lane_header=unresolved + AXES,
            shim=_shim_with(AXES, name="build-test (${{ matrix.missing }})"),
        )
    )
    assert any("may carry only the pull-request guard" in item for item in found), found


def test_a_matrix_that_expands_to_no_cell_fails_closed() -> None:
    """A matrix whose every cell is excluded publishes nothing, so it is refused."""
    empty = AXES + (
        "        exclude:\n          - os: linux\n          - os: windows\n"
    )
    found = _findings(_workflow(lane_header=NAME + empty, shim=_shim_with(empty)))
    assert any("may carry only the pull-request guard" in item for item in found), found


def test_a_static_name_on_a_matrix_job_fails_closed() -> None:
    """GitHub decorates a static name on a matrix job, so it is not compared."""
    found = _findings(
        _workflow(
            lane_header="    name: coverage\n" + AXES,
            shim=_shim_with(AXES, name="coverage"),
        )
    )
    assert any("may carry only the pull-request guard" in item for item in found), found


def test_a_boolean_axis_renders_as_github_does() -> None:
    """A boolean `true` axis and a string `'true'` axis publish the same name."""
    lane = "    strategy:\n      matrix:\n        os: [true]\n"
    shim = "    strategy:\n      matrix:\n        os: ['true']\n"
    found = _findings(_workflow(lane_header=NAME + lane, shim=_shim_with(shim)))
    assert found == []
