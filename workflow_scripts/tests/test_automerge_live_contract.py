"""Verify decisions, request variables and timing together at the live boundary."""

from __future__ import annotations

import typing as typ

import pytest

from workflow_scripts import dependabot_automerge as helper
from workflow_scripts.dependabot_decision import AutomergeConfig, MergeMethod
from workflow_scripts.dependabot_github import PullRequestRef, fetch_pull_request
from workflow_scripts.tests.dependabot_graphql_double import (
    ARMED,
    DEPENDABOT,
    HEAD_OID,
    TEST_TOKEN,
    Branch,
    commit_node,
    pull_request_node,
)

if typ.TYPE_CHECKING:
    from workflow_scripts.graphql_client import JsonValue


@pytest.mark.parametrize(
    ("states", "status", "reason", "mutation"),
    [
        (["DIRTY"], "skipped", "merge-state-dirty", None),
        (["BEHIND"], "skipped", "merge-state-behind", None),
        (["MERGED"], "skipped", "already-merged", None),
        (["CONFLICTING"], "skipped", "mergeable-conflicting", None),
        (["UNKNOWN"] * 4, "skipped", "merge-state-unknown", None),
        (["ARMED"], "enabled", "already-enabled", None),
        (["UNKNOWN", "ARMED"], "enabled", "already-enabled", None),
        (["CLEAN"], "merged", "merged-directly", "mergePullRequest"),
        (["HAS_HOOKS"], "merged", "merged-directly", "mergePullRequest"),
        (["UNSTABLE"], "merged", "merged-directly", "mergePullRequest"),
        (["BLOCKED"], "enabled", "enabled", "enablePullRequestAutoMerge"),
        (["PENDING", "BLOCKED"], "enabled", "enabled", "enablePullRequestAutoMerge"),
    ],
)
def test_live_request_sequence(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    states: list[str],
    status: str,
    reason: str,
    mutation: str | None,
) -> None:
    """Only accepted decisions may mutate the audited head, once."""
    delays: list[float] = []
    monkeypatch.setattr(helper.time, "sleep", delays.append)
    monkeypatch.setenv("AUTOMERGE_MERGE_STATE_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("AUTOMERGE_MERGE_STATE_BASE_SLEEP_SECONDS", "2")
    monkeypatch.setenv("AUTOMERGE_MERGE_STATE_MAX_SLEEP_SECONDS", "5")
    pending = list(states)
    writes: list[str] = []

    def query(
        token: str, document: str, variables: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Serve the prescribed snapshots and record exact mutation bindings."""
        assert token == TEST_TOKEN
        if "mutation" in document:
            assert not pending
            assert mutation is not None
            assert f"{mutation}(" in document
            assert variables == {
                "pullRequestId": "PR_node",
                "mergeMethod": "REBASE",
                "expectedHeadOid": HEAD_OID,
            }
            writes.append(mutation)
            return {}
        assert (
            variables.items()
            >= {"owner": "acme", "name": "project", "number": 7}.items()
        )
        state = pending.pop(0)
        pages = [[commit_node(HEAD_OID, DEPENDABOT)]]
        node = pull_request_node(Branch(pages=pages), pages, 0)
        if state == "ARMED":
            node["autoMergeRequest"] = ARMED
        elif state in {"PENDING", "CONFLICTING"}:
            node["mergeable"] = "UNKNOWN" if state == "PENDING" else state
        else:
            node["mergeStateStatus"] = state
        return {"repository": {"pullRequest": node}}

    helper._handle_live_execution(
        helper.RuntimeContext("acme/project", None, 7),
        run=helper.LiveRun(
            TEST_TOKEN,
            query,
            AutomergeConfig(MergeMethod.REBASE, "dependencies", dry_run=False),
        ),
    )
    assert not pending
    assert delays == [2, 4, 5][: len(states) - 1]
    assert writes == ([mutation] if mutation else [])
    lines = capsys.readouterr().out.splitlines()
    assert f"automerge_status={status}" in lines
    assert f"automerge_reason={reason}" in lines


@pytest.mark.parametrize("data", [{}, {"repository": {}}])
def test_missing_pull_request(
    data: dict[str, JsonValue], capsys: pytest.CaptureFixture[str]
) -> None:
    """Missing repository and missing node both identify the requested PR."""
    with pytest.raises(SystemExit):
        fetch_pull_request(
            TEST_TOKEN, PullRequestRef("a", "b", 7), query=lambda *_: data
        )
    assert capsys.readouterr().err == (
        "automerge_status=error\nautomerge_error=Pull request a/b#7 was not found.\n"
    )


def test_partial_payload() -> None:
    """Draft status survives even when optional fields are absent."""
    data: dict[str, JsonValue] = {"repository": {"pullRequest": {"isDraft": True}}}
    snapshot = fetch_pull_request(
        TEST_TOKEN, PullRequestRef("a", "b", 7), query=lambda *_: data
    )
    assert snapshot.is_draft
    assert snapshot.author == ""
    assert snapshot.labels == ()
    assert snapshot.merge_state_status == "UNKNOWN"
    assert snapshot.mergeable_state == "UNKNOWN"
