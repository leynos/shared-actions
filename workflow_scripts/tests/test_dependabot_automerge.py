"""Unit tests for the dependabot auto-merge helper script."""

from __future__ import annotations

import dataclasses
import json
import typing as typ

import httpx
import pytest

from workflow_scripts import (
    dependabot_automerge,
    graphql_client,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

# Test-only constant (not a real credential)
TEST_TOKEN = "test-token"  # noqa: S105


@dataclasses.dataclass(frozen=True, slots=True)
class DryRunTestCase:
    """Test case parameters for dry-run skip scenarios."""

    event_data: dict[str, object]
    expected_reason: str
    test_id: str


@dataclasses.dataclass(frozen=True, slots=True)
class LiveExecutionTestCase:
    """Test case parameters for live execution scenarios.

    ``expected_status`` and ``merge_state_status`` are `str`, not the
    enums the production code uses. These are the wire values the run
    must write and the run must read, asserted against captured output,
    so writing them out here compares two readings rather than comparing
    one reading with itself. Importing `DecisionStatus` would make a
    renamed member pass this suite unchanged.
    """

    pr_number: int
    merge_state_status: str | None
    mergeable: str | None
    auto_merge_request: dict[str, object] | None
    should_enable: bool
    expected_status: str
    expected_reason: str
    test_id: str
    should_merge: bool = False


def _write_event(tmp_path: Path, payload: dict[str, object]) -> Path:
    """Write an event payload to a temporary JSON file.

    Parameters
    ----------
    tmp_path : Path
        pytest temporary directory fixture.
    payload : dict
        The event payload to serialize.

    Returns
    -------
    Path
        Path to the created event.json file.
    """
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(payload), encoding="utf-8")
    return event_path


def _build_live_execution_mock(
    test_case: LiveExecutionTestCase,
) -> typ.Callable[[str, str, dict[str, object]], dict[str, object]]:
    """Build a mock GraphQL handler for live execution tests."""
    calls = {"enable": 0, "merge": 0}

    def handler(
        _token: str, query: str, _variables: dict[str, object]
    ) -> dict[str, object]:
        """Count enable and merge mutations and answer the PR query otherwise."""
        if "enablePullRequestAutoMerge" in query:
            calls["enable"] += 1
            return {
                "enablePullRequestAutoMerge": {
                    "pullRequest": {"number": test_case.pr_number}
                }
            }
        if "mergePullRequest" in query:
            calls["merge"] += 1
            return {
                "mergePullRequest": {
                    "pullRequest": {"number": test_case.pr_number, "merged": True}
                }
            }
        return {
            "repository": {
                "pullRequest": {
                    "id": f"PR_{test_case.pr_number}",
                    "number": test_case.pr_number,
                    "headRefOid": "0" * 40,
                    "isDraft": False,
                    "mergeStateStatus": test_case.merge_state_status,
                    "mergeable": test_case.mergeable,
                    "author": {"login": "dependabot[bot]"},
                    "labels": {"nodes": [{"name": "dependencies"}]},
                    "autoMergeRequest": test_case.auto_merge_request,
                }
            }
        }

    handler.calls = calls  # type: ignore[attr-defined]
    return handler


# ---------------------------------------------------------------------------
# Helper function tests
# ---------------------------------------------------------------------------


class TestNormalizeMergeMethod:
    """Tests for _normalize_merge_method."""

    @pytest.mark.parametrize(
        ("input_value", "expected"),
        [
            ("squash", "SQUASH"),
            ("SQUASH", "SQUASH"),
            ("  squash  ", "SQUASH"),
            ("merge", "MERGE"),
            ("rebase", "REBASE"),
        ],
    )
    def test_valid_values(self, input_value: str, expected: str) -> None:
        """Valid merge methods are normalized correctly."""
        result = dependabot_automerge._normalize_merge_method(input_value)
        assert result.name == expected, f"Expected {expected} for input '{input_value}'"

    def test_invalid_value_raises(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Invalid merge methods cause a failure."""
        with pytest.raises(SystemExit, match="1"):
            dependabot_automerge._normalize_merge_method("invalid")
        assert capsys.readouterr().err == (
            "automerge_status=error\nautomerge_error=Invalid merge_method 'invalid'. "
            "Allowed: merge, rebase, squash.\n"
        )


class TestNormalizeLabel:
    """Tests for _normalize_label."""

    @pytest.mark.parametrize(
        ("input_value", "expected"),
        [
            ("dependencies", "dependencies"),
            ("  dependencies  ", "dependencies"),
            ("", None),
            ("   ", None),
            (None, None),
        ],
    )
    def test_whitespace_handling(
        self, input_value: str | None, expected: str | None
    ) -> None:
        """Labels are trimmed and empty strings become None."""
        result = dependabot_automerge._normalize_label(input_value)
        assert result == expected, f"Expected {expected!r} for input {input_value!r}"


class TestResolveRepository:
    """Tests for _resolve_repository."""

    def test_explicit_repository_used(self) -> None:
        """Explicit repository input takes precedence."""
        result = dependabot_automerge._resolve_repository(
            "explicit/repo", {"repository": {"full_name": "event/repo"}}
        )
        assert result == "explicit/repo", "Explicit repo should take precedence"

    def test_event_fallback(self) -> None:
        """Falls back to event payload when no explicit repo."""
        result = dependabot_automerge._resolve_repository(
            None, {"repository": {"full_name": "event/repo"}}
        )
        assert result == "event/repo", "Should fall back to event repo"

    def test_env_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Falls back to GITHUB_REPOSITORY env var."""
        monkeypatch.setenv("GITHUB_REPOSITORY", "env/repo")
        result = dependabot_automerge._resolve_repository(None, None)
        assert result == "env/repo", "Should fall back to env var"

    @pytest.mark.parametrize(
        "event", [None, {"repository": "a/b"}, {"repository": {"full_name": 5}}]
    )
    def test_missing_repository_raises(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        event: dict[str, graphql_client.JsonValue] | None,
    ) -> None:
        """Raises when no repository can be determined."""
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
        with pytest.raises(SystemExit, match="1"):
            dependabot_automerge._resolve_repository(None, event)
        assert capsys.readouterr().err == (
            "automerge_status=error\nautomerge_error=Repository not provided. "
            "Set INPUT_REPOSITORY or GITHUB_REPOSITORY.\n"
        )


class TestResolvePullRequestNumber:
    """Tests for _resolve_pull_request_number."""

    def test_explicit_number_used(self) -> None:
        """Explicit PR number takes precedence."""
        result = dependabot_automerge._resolve_pull_request_number(
            42, {"pull_request": {"number": 99}}
        )
        assert result == 42, "Explicit number should take precedence"

    def test_event_fallback(self) -> None:
        """Falls back to event payload when no explicit number."""
        result = dependabot_automerge._resolve_pull_request_number(
            None, {"pull_request": {"number": 99}}
        )
        assert result == 99, "Should fall back to event number"

    def test_string_number_parsed(self) -> None:
        """String numbers in event are converted to int."""
        result = dependabot_automerge._resolve_pull_request_number(
            None, {"pull_request": {"number": "123"}}
        )
        assert result == 123, "String number should be parsed"

    @pytest.mark.parametrize(
        "event",
        [{"action": "opened"}, {"pull_request": {}}, {"pull_request": {"number": "x"}}],
    )
    def test_missing_number_raises(
        self,
        event: dict[str, graphql_client.JsonValue],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Raises when no PR number can be determined."""
        with pytest.raises(SystemExit, match="1"):
            dependabot_automerge._resolve_pull_request_number(None, event)
        assert capsys.readouterr().err == (
            "automerge_status=error\nautomerge_error=Pull request number not provided. "
            "Set INPUT_PULL_REQUEST_NUMBER or include it in the event payload.\n"
        )


# ---------------------------------------------------------------------------
# GraphQL request tests
# ---------------------------------------------------------------------------


class TestRequestGraphql:
    """Tests for request_graphql error handling."""

    def test_http_error_after_retries(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """HTTP errors are retried and then fail."""
        connect_error = httpx.ConnectError("Connection failed")

        def raise_error(*_args: object, **_kwargs: object) -> typ.NoReturn:
            """Raise the prepared connection error for any POST."""
            raise connect_error

        monkeypatch.setattr(httpx.Client, "post", raise_error)

        with pytest.raises(SystemExit, match="1"):
            graphql_client.request_graphql(
                TEST_TOKEN, "query {}", {}, sleep=lambda _: None
            )

    def test_client_error_not_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """4xx errors fail immediately without retry."""
        call_count = 0

        def mock_post(*_args: object, **_kwargs: object) -> httpx.Response:
            """Count the call and return a 400 response."""
            nonlocal call_count
            call_count += 1
            return httpx.Response(400, text="Bad Request")

        monkeypatch.setattr(httpx.Client, "post", mock_post)

        with pytest.raises(SystemExit, match="1"):
            graphql_client.request_graphql(TEST_TOKEN, "query {}", {})

        assert call_count == 1, "4xx errors should not be retried"

    def test_non_json_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Non-JSON responses cause a failure."""

        def mock_post(*_args: object, **_kwargs: object) -> httpx.Response:
            """Return a 200 response whose body is not JSON."""
            return httpx.Response(200, content=b"not json")

        monkeypatch.setattr(httpx.Client, "post", mock_post)

        with pytest.raises(SystemExit, match="1"):
            graphql_client.request_graphql(TEST_TOKEN, "query {}", {})

    def test_graphql_errors_fail(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """GraphQL errors in response cause a failure."""

        def mock_post(*_args: object, **_kwargs: object) -> httpx.Response:
            """Return a 200 response carrying a GraphQL error list."""
            return httpx.Response(
                200, json={"errors": [{"message": "Something went wrong"}]}
            )

        monkeypatch.setattr(httpx.Client, "post", mock_post)

        with pytest.raises(SystemExit, match="1"):
            graphql_client.request_graphql(TEST_TOKEN, "query {}", {})


# ---------------------------------------------------------------------------
# Dry-run skip tests (parametrized)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "test_case",
    [
        DryRunTestCase(
            event_data={
                "pull_request": {
                    "number": 7,
                    "draft": False,
                    "user": {"login": "someone"},
                    "labels": [{"name": "dependencies"}],
                },
                "repository": {"full_name": "acme/example"},
            },
            expected_reason="author-not-dependabot",
            test_id="non_dependabot_author",
        ),
        DryRunTestCase(
            event_data={
                "pull_request": {
                    "number": 8,
                    "draft": True,
                    "user": {"login": "dependabot[bot]"},
                    "labels": [{"name": "dependencies"}],
                },
                "repository": {"full_name": "acme/example"},
            },
            expected_reason="draft-pr",
            test_id="draft_pr",
        ),
        DryRunTestCase(
            event_data={
                "pull_request": {
                    "number": 10,
                    "draft": False,
                    "user": {"login": "dependabot[bot]"},
                    "labels": [{"name": "other-label"}],
                },
                "repository": {"full_name": "acme/example"},
            },
            expected_reason="missing-label:dependencies",
            test_id="missing_label",
        ),
    ],
    ids=lambda tc: tc.test_id,
)
def test_dry_run_skips(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    test_case: DryRunTestCase,
) -> None:
    """Dry-run mode skips PRs that don't meet eligibility criteria."""
    event_path = _write_event(tmp_path, test_case.event_data)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))

    dependabot_automerge.main(
        github_token=TEST_TOKEN,
        options=dependabot_automerge.AutomergeOptions(
            dry_run=True,
            required_label="dependencies",
        ),
    )

    captured = capsys.readouterr()
    assert "automerge_status=skipped" in captured.out, (
        f"[{test_case.test_id}] Expected skipped status"
    )
    assert f"automerge_reason={test_case.expected_reason}" in captured.out, (
        f"[{test_case.test_id}] Expected reason {test_case.expected_reason}"
    )


def test_a_dry_run_reports_the_commit_audit_as_unreadable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A dry run reads no commits, and must not claim it did.

    The event payload carries no commit list, so the audit never runs.
    Reporting `clean` would put a check that was never made into the one
    output meant to be counted across repositories, and the warning that
    explains the gap would not be printed either.
    """
    event_path = _write_event(
        tmp_path,
        {
            "pull_request": {
                "number": 42,
                "user": {"login": "dependabot[bot]"},
                "draft": False,
                "labels": [{"name": "dependencies"}],
            },
            "repository": {"full_name": "acme/example"},
        },
    )
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))

    dependabot_automerge.main(
        github_token=TEST_TOKEN,
        options=dependabot_automerge.AutomergeOptions(
            dry_run=True,
            required_label="dependencies",
        ),
    )

    captured = capsys.readouterr()
    assert "automerge_commit_audit=unreadable" in captured.out, captured.out
    assert "could not read the commits" in captured.out, (
        "the dry run must say the commit check did not run"
    )


# ---------------------------------------------------------------------------
# Other integration tests
# ---------------------------------------------------------------------------


def test_dry_run_requires_event_payload(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Dry-run mode errors without a pull_request event payload."""
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/example")

    with pytest.raises(SystemExit, match="1"):
        dependabot_automerge.main(
            github_token=TEST_TOKEN,
            options=dependabot_automerge.AutomergeOptions(
                dry_run=True,
                required_label="dependencies",
            ),
        )

    captured = capsys.readouterr()
    assert "automerge_status=error" in captured.err, "Expected error status"
    assert "Dry-run mode requires GITHUB_EVENT_PATH" in captured.err, (
        "Expected specific error message"
    )


@pytest.mark.parametrize("login", ["dependabot[bot]", "dependabot"])
def test_dry_run_eligible_dependabot(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    login: str,
) -> None:
    """Eligible Dependabot PRs log dry-run readiness."""
    event = {
        "pull_request": {
            "number": 9,
            "draft": False,
            "user": {"login": login},
            "labels": [{"name": "dependencies"}],
        },
        "repository": {"full_name": "acme/example"},
    }
    event_path = _write_event(tmp_path, event)

    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))

    dependabot_automerge.main(
        github_token=TEST_TOKEN,
        options=dependabot_automerge.AutomergeOptions(
            dry_run=True,
            required_label="dependencies",
        ),
    )

    captured = capsys.readouterr()
    assert "automerge_status=dry-run" in captured.out, "Expected dry-run status"
    assert "automerge_reason=eligible" in captured.out, "Expected eligible reason"


@pytest.mark.parametrize(
    "test_case",
    [
        LiveExecutionTestCase(
            pr_number=12,
            merge_state_status="HAS_HOOKS",
            mergeable="MERGEABLE",
            auto_merge_request=None,
            should_enable=False,
            expected_status="merged",
            expected_reason="merged-directly",
            test_id="merge_state_has_hooks_merges_directly",
            should_merge=True,
        ),
        LiveExecutionTestCase(
            pr_number=13,
            merge_state_status="DIRTY",
            mergeable="MERGEABLE",
            auto_merge_request=None,
            should_enable=False,
            expected_status="skipped",
            expected_reason="merge-state-dirty",
            test_id="merge_state_dirty_skips",
        ),
        LiveExecutionTestCase(
            pr_number=14,
            merge_state_status="BLOCKED",
            mergeable="MERGEABLE",
            auto_merge_request=None,
            should_enable=True,
            expected_status="enabled",
            expected_reason="enabled",
            test_id="merge_state_blocked_enables",
        ),
        LiveExecutionTestCase(
            pr_number=15,
            merge_state_status="BEHIND",
            mergeable="MERGEABLE",
            auto_merge_request=None,
            should_enable=False,
            expected_status="skipped",
            expected_reason="merge-state-behind",
            test_id="merge_state_behind_skips",
        ),
        LiveExecutionTestCase(
            pr_number=22,
            merge_state_status="UNSTABLE",
            mergeable="MERGEABLE",
            auto_merge_request=None,
            should_enable=False,
            expected_status="merged",
            expected_reason="merged-directly",
            test_id="merge_state_unstable_merges_directly",
            should_merge=True,
        ),
        LiveExecutionTestCase(
            pr_number=24,
            merge_state_status="CLEAN",
            mergeable="MERGEABLE",
            auto_merge_request=None,
            should_enable=False,
            expected_status="merged",
            expected_reason="merged-directly",
            test_id="merge_state_clean_merges_directly",
            should_merge=True,
        ),
        LiveExecutionTestCase(
            pr_number=25,
            merge_state_status="MERGED",
            mergeable="UNKNOWN",
            auto_merge_request=None,
            should_enable=False,
            expected_status="skipped",
            expected_reason="already-merged",
            test_id="merge_state_merged_skips",
        ),
        LiveExecutionTestCase(
            pr_number=23,
            merge_state_status="DIRTY",
            mergeable="CONFLICTING",
            auto_merge_request=None,
            should_enable=False,
            expected_status="skipped",
            expected_reason="mergeable-conflicting",
            test_id="mergeable_conflicting_skips",
        ),
        LiveExecutionTestCase(
            pr_number=16,
            merge_state_status="CLEAN",
            mergeable="MERGEABLE",
            auto_merge_request={
                "enabledAt": "2024-01-01T00:00:00Z",
                "mergeMethod": "SQUASH",
            },
            should_enable=False,
            expected_status="enabled",
            expected_reason="already-enabled",
            test_id="already_enabled_detected",
        ),
    ],
    ids=lambda tc: tc.test_id,
)
def test_live_execution_scenarios(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    test_case: LiveExecutionTestCase,
) -> None:
    """Live execution scenarios share common GraphQL mock wiring."""
    handler = _build_live_execution_mock(test_case)
    monkeypatch.setattr(dependabot_automerge, "request_graphql", handler)
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)

    dependabot_automerge.main(
        github_token=TEST_TOKEN,
        options=dependabot_automerge.AutomergeOptions(
            repository="acme/example",
            pull_request_number=test_case.pr_number,
        ),
    )

    captured = capsys.readouterr()
    assert f"automerge_status={test_case.expected_status}" in captured.out, (
        f"[{test_case.test_id}] Expected {test_case.expected_status} status"
    )
    assert f"automerge_reason={test_case.expected_reason}" in captured.out, (
        f"[{test_case.test_id}] Expected reason {test_case.expected_reason}"
    )
    enable_calls = handler.calls["enable"]  # type: ignore[attr-defined]
    expected_calls = 1 if test_case.should_enable else 0
    assert enable_calls == expected_calls, (
        f"[{test_case.test_id}] Expected enable calls to be {expected_calls}"
    )
    merge_calls = handler.calls["merge"]  # type: ignore[attr-defined]
    expected_merge_calls = 1 if test_case.should_merge else 0
    assert merge_calls == expected_merge_calls, (
        f"[{test_case.test_id}] Expected merge calls to be {expected_merge_calls}"
    )


def test_retries_until_merge_state_known(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Mergeability UNKNOWN is retried before enabling auto-merge."""
    calls: dict[str, int] = {"fetch": 0}
    monkeypatch.setattr(dependabot_automerge.time, "sleep", lambda _seconds: None)

    def fake_request(
        _token: str, query: str, _variables: dict[str, object]
    ) -> dict[str, object]:
        """Answer the first PR fetch as unknown and later fetches as mergeable."""
        if "enablePullRequestAutoMerge" in query:
            return {"enablePullRequestAutoMerge": {"pullRequest": {"number": 21}}}
        calls["fetch"] += 1
        merge_state = "UNKNOWN" if calls["fetch"] == 1 else "BLOCKED"
        mergeable_state = "UNKNOWN" if calls["fetch"] == 1 else "MERGEABLE"
        return {
            "repository": {
                "pullRequest": {
                    "id": "PR_21",
                    "number": 21,
                    "headRefOid": "0" * 40,
                    "isDraft": False,
                    "mergeStateStatus": merge_state,
                    "mergeable": mergeable_state,
                    "author": {"login": "dependabot[bot]"},
                    "labels": {"nodes": [{"name": "dependencies"}]},
                    "autoMergeRequest": None,
                }
            }
        }

    monkeypatch.setattr(dependabot_automerge, "request_graphql", fake_request)
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)

    dependabot_automerge.main(
        github_token=TEST_TOKEN,
        options=dependabot_automerge.AutomergeOptions(
            repository="acme/example",
            pull_request_number=21,
        ),
    )

    captured = capsys.readouterr()
    assert calls["fetch"] >= 2, "Expected merge state to be refreshed"
    assert "automerge_status=enabled" in captured.out, "Expected enabled status"
