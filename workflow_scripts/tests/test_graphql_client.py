"""Verify the public retry contract independently of schedule implementation."""

from __future__ import annotations

import pytest

from workflow_scripts import graphql_client

# Test-only constant (not a real credential)
TEST_TOKEN: str = "test-token"  # noqa: S105


class TestRequestGraphqlRetries:
    """The retry loop's attempt budget."""

    def test_connection_errors_retry_then_fail(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A persistent connection error retries three times, then fails."""
        seen: list[tuple[str, str, dict[str, object]]] = []

        def fake_execute(token: str, query: str, variables: dict[str, object]) -> None:
            """Record the arguments forwarded to each retry attempt."""
            seen.append((token, query, variables.copy()))

        monkeypatch.setattr(graphql_client, "_execute_graphql_attempt", fake_execute)
        delays: list[float] = []
        variables: dict[str, object] = {"n": 1}
        expected_variables = variables.copy()
        with pytest.raises(SystemExit):
            graphql_client.request_graphql(
                TEST_TOKEN, "query {}", variables, sleep=delays.append
            )
        assert delays == [1, 2, 4]
        assert (
            "GitHub API request failed after retries: connection error"
            in capsys.readouterr().err
        )
        assert len(seen) == 4, (
            "one initial attempt plus three retries should run before failing"
        )
        assert seen == [(TEST_TOKEN, "query {}", expected_variables)] * 4, (
            "the token, query, and variables should reach each attempt unchanged"
        )
