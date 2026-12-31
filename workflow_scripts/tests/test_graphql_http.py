"""Exercise the GraphQL request and response contract without network traffic."""

from __future__ import annotations

import json

import httpx
import pytest

from workflow_scripts import graphql_client


@pytest.fixture
def replies(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Response]:
    """Record the request contract on every attempt and consume scripted replies."""
    pending: list[httpx.Response] = []
    client = httpx.Client

    def respond(request: httpx.Request) -> httpx.Response:
        """Check the wire request before returning the next response."""
        assert request.method == "POST"
        assert str(request.url) == "https://api.github.com/graphql"
        assert request.headers["Authorization"] == "Bearer example"
        assert request.headers["Accept"] == "application/vnd.github+json"
        assert json.loads(request.content) == {
            "query": "query Example",
            "variables": {"number": 7},
        }
        return pending.pop(0)

    def offline(*, timeout: float) -> httpx.Client:
        """Use a fresh client per attempt with a shared script."""
        assert timeout == 30
        return client(transport=httpx.MockTransport(respond), timeout=timeout)

    monkeypatch.setattr(graphql_client.httpx, "Client", offline)
    return pending


def _request() -> dict[str, graphql_client.JsonValue]:
    """Call the public client with distinct request fields."""
    return graphql_client.request_graphql("example", "query Example", {"number": 7})


@pytest.mark.parametrize(
    ("status", "headers", "reason"),
    [
        (403, {"retry-after": "5"}, "rate limited"),
        (429, {"x-ratelimit-remaining": "0"}, "rate limited"),
        (403, {"x-ratelimit-remaining": "0"}, "rate limited"),
        (500, {}, "error"),
        (501, {}, "error"),
    ],
)
def test_transient_failures_preserve_the_final_diagnostic(
    replies: list[httpx.Response],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status: int,
    headers: dict[str, str],
    reason: str,
) -> None:
    """Every retry preserves the request and only the last response is reported."""
    delays: list[float] = []
    monkeypatch.setattr(graphql_client.time, "sleep", delays.append)
    replies.extend(
        httpx.Response(status, headers=headers, text=f"failure {i}") for i in range(4)
    )
    with pytest.raises(SystemExit) as error:
        _request()
    assert error.value.code == 1
    assert delays == [1, 2, 4]
    assert not replies
    code = str(status) if reason == "error" else f"({status})"
    assert capsys.readouterr().err == (
        "automerge_status=error\n"
        f"automerge_error=GitHub API {reason} {code} after retries: failure 3\n"
    )


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429, 499])
def test_permanent_errors_fail_immediately(
    replies: list[httpx.Response],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status: int,
) -> None:
    """A positive rate budget and ordinary client errors cannot trigger retry."""
    monkeypatch.setattr(graphql_client.time, "sleep", pytest.fail)
    headers = {"x-ratelimit-remaining": "1"}
    if status not in {403, 429}:
        headers["retry-after"] = "1"
    replies.append(httpx.Response(status, headers=headers, text="denied"))
    with pytest.raises(SystemExit):
        _request()
    assert capsys.readouterr().err == (
        f"automerge_status=error\nautomerge_error=GitHub API error {status}: denied\n"
    )


def test_success_after_retry(
    replies: list[httpx.Response], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Return just the successful payload after a transient server error."""
    delays: list[float] = []
    monkeypatch.setattr(graphql_client.time, "sleep", delays.append)
    replies.extend([httpx.Response(503), httpx.Response(200, json={"data": {"n": 2}})])
    assert _request() == {"n": 2}
    assert delays == [1]


@pytest.mark.parametrize(
    ("body", "diagnostic"),
    [
        ("[]", "response was not a JSON object."),
        ('{"errors":["invalid"]}', "GraphQL errors: ['invalid']"),
        ("{}", "returned no data."),
        ('{"data":[]}', "returned invalid data payload."),
        ("!", "response was not valid JSON: Expecting value: line 1 column 1 (char 0)"),
    ],
)
def test_malformed_success_response(
    replies: list[httpx.Response],
    capsys: pytest.CaptureFixture[str],
    body: str,
    diagnostic: str,
) -> None:
    """A successful HTTP status alone cannot supply GraphQL data."""
    replies.append(httpx.Response(200, text=body))
    with pytest.raises(SystemExit):
        _request()
    assert capsys.readouterr().err == (
        f"automerge_status=error\nautomerge_error=GitHub API {diagnostic}\n"
    )
