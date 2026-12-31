"""Audit actual GraphQL documents against a disposable loopback listener.

Run with ``make test-dependabot-simulacat``. The integration dependencies stay
out of the ordinary offline unit suite.
"""

from __future__ import annotations

import os
import typing as typ
from pathlib import Path

from simulacat.orchestration import seeded_graphql

from workflow_scripts import dependabot_github as github
from workflow_scripts import graphql_client
from workflow_scripts.dependabot_commit_audit import ForeignCommit
from workflow_scripts.dependabot_merge_state import MergeableState, MergeStateStatus

if typ.TYPE_CHECKING:
    import pytest


def test_foreign_commit_on_last_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject an otherwise eligible branch when a later page adds a human."""
    ref = github.PullRequestRef("acme", "demo", 3)
    bot = "dependabot"
    human = "ada"
    tip = "a" * 40
    membership = [
        {"sha": f"{number:040x}", "logins": [bot]}
        for number in range(github.COMMIT_PAGE_SIZE)
    ]
    membership.append({"sha": tip, "logins": [human]})
    seed = {
        "users": [{"login": name, "organizations": []} for name in (bot, human)],
        "organizations": [{"login": ref.owner}],
        "repositories": [{"owner": ref.owner, "name": ref.repo}],
        "branches": [],
        "blobs": [],
        "issues": [],
        "refs": [],
        "commits": [],
        "pullRequests": [
            {
                "owner": ref.owner,
                "repo": ref.repo,
                "number": ref.number,
                "title": "Bump a dependency",
                "user": {"login": bot},
                "labels": [{"name": "dependencies"}],
                "base": {"ref": "main", "sha": "b" * 40},
                "head": {"ref": "upgrade", "sha": tip},
                "mergeable": True,
                "mergeable_state": "clean",
                "commit_authors": membership,
            }
        ],
    }
    entrypoint = Path(os.environ["SIMULACAT_CORE"]) / "bin" / "seeded.cjs"
    with seeded_graphql(seed, entrypoint) as endpoint:
        monkeypatch.setattr(graphql_client, "GRAPHQL_ENDPOINT", endpoint)
        result = github.fetch_pull_request(
            "local-only", ref, query=graphql_client.request_graphql
        )

    assert result.author == bot
    assert result.labels == ("dependencies",)
    assert result.head_oid == tip
    assert result.mergeable_state is MergeableState.MERGEABLE
    assert result.merge_state_status is MergeStateStatus.CLEAN
    assert result.commits_readable
    assert result.commit_pages_read == 2
    assert result.commits_audited == len(membership)
    assert result.foreign_commits == (ForeignCommit(tip, human),)
