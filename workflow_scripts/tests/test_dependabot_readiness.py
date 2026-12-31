"""Branch readiness precedence holds independently of GitHub response fields."""

import pytest

from workflow_scripts.dependabot_merge_state import (
    MergeReadiness,
    Rejection,
    classify_merge_state,
)


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        (
            MergeReadiness(
                conflict=True, rejection=Rejection.OUTDATED, ready=False, pending=False
            ),
            ("skip", "mergeable-conflicting"),
        ),
        (
            MergeReadiness(
                conflict=False, rejection=Rejection.OUTDATED, ready=False, pending=True
            ),
            ("skip", "merge-state-behind"),
        ),
        (
            MergeReadiness(conflict=False, rejection=None, ready=True, pending=True),
            ("merge", "already-mergeable"),
        ),
        (
            MergeReadiness(conflict=False, rejection=None, ready=False, pending=True),
            ("retry", "merge-state-unknown"),
        ),
        (
            MergeReadiness(conflict=False, rejection=None, ready=False, pending=False),
            ("ok", None),
        ),
    ],
)
def test_independent_readiness_facts(
    facts: MergeReadiness, expected: tuple[str, str | None]
) -> None:
    """Conflicts and refusals override pending checks, followed by readiness."""
    assert classify_merge_state(facts) == expected
