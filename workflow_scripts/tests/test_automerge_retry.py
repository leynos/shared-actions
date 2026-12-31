"""Measure refresh reads independently of Tenacity's internal attempt counter."""

from __future__ import annotations

import pytest

from workflow_scripts import dependabot_automerge as helper
from workflow_scripts.dependabot_decision import AutomergeConfig, MergeMethod
from workflow_scripts.dependabot_github import PullRequestRef, fetch_pull_request
from workflow_scripts.dependabot_merge_state import MergeStateRetryConfig
from workflow_scripts.tests.dependabot_graphql_double import (
    DEPENDABOT,
    HEAD_OID,
    TEST_TOKEN,
    Branch,
    build_graphql,
    commit_node,
)


@pytest.mark.parametrize(
    ("state", "budget", "expected"),
    [
        ("UNKNOWN", 0, []),
        ("UNKNOWN", 4, [2, 4, 5, 5]),
        ("BLOCKED", 4, []),
    ],
)
def test_refresh_budget_includes_the_initial_read(
    capsys: pytest.CaptureFixture[str],
    state: str,
    budget: int,
    expected: list[int],
) -> None:
    """Only retries wait, and exhaustion returns the last snapshot unchanged."""
    query, calls = build_graphql(
        Branch(pages=[[commit_node(HEAD_OID, DEPENDABOT)]], merge_state=state)
    )
    delays: list[float] = []
    run = helper.LiveRun(
        token=TEST_TOKEN,
        query=query,
        config=AutomergeConfig(MergeMethod.SQUASH, "dependencies", dry_run=False),
        sleep=delays.append,
    )
    initial = fetch_pull_request(
        TEST_TOKEN, PullRequestRef("acme", "app", 7), query=query
    )
    final = helper._refresh_merge_state(
        initial, run=run, retry=MergeStateRetryConfig(budget, 2, 5)
    )
    assert final.merge_state_status == state
    assert delays == expected
    assert len(calls.cursors) == len(expected) + 1
    assert (
        f"metric dependabot-automerge.refresh.attempts={len(calls.cursors)}"
        in capsys.readouterr().out.splitlines()
    )
