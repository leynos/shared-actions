"""Contracts for event and retry inputs to the auto-merge workflow."""

from __future__ import annotations

import typing as typ

import pytest

from workflow_scripts import dependabot_automerge as helper
from workflow_scripts.dependabot_merge_state import (
    MergeStateRetryConfig,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

    from workflow_scripts.graphql_client import JsonValue

ATTEMPTS = "AUTOMERGE_MERGE_STATE_MAX_ATTEMPTS"
BASE = "AUTOMERGE_MERGE_STATE_BASE_SLEEP_SECONDS"
CAP = "AUTOMERGE_MERGE_STATE_MAX_SLEEP_SECONDS"


@pytest.mark.parametrize(
    ("inputs", "expected"),
    [
        ((None, None, None), (3, 2.0, 30.0)),
        (("", "", ""), (3, 2.0, 30.0)),
        (("0", "0", "0"), (0, 0.0, 0.0)),
        (("5", "0.5", "4.5"), (5, 0.5, 4.5)),
    ],
)
def test_retry_environment(
    monkeypatch: pytest.MonkeyPatch,
    inputs: tuple[str | None, ...],
    expected: tuple[int, float, float],
) -> None:
    """Zero disables delays or attempts and differs from an absent setting."""
    for name, value in zip((ATTEMPTS, BASE, CAP), inputs, strict=True):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    assert helper.merge_state_retry_config() == MergeStateRetryConfig(*expected)


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        (ATTEMPTS, "-1", "a non-negative integer"),
        (ATTEMPTS, "two", "an integer"),
        (BASE, "-0.1", "a non-negative number"),
        (BASE, "long", "a number"),
        (CAP, "inf", "a finite number"),
        (CAP, "nan", "a finite number"),
    ],
)
def test_invalid_retry_input(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    value: str,
    expected: str,
) -> None:
    """Report the offending setting and the accepted domain."""
    for setting in (ATTEMPTS, BASE, CAP):
        monkeypatch.delenv(setting, raising=False)
    monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit):
        helper.merge_state_retry_config()
    assert capsys.readouterr().err == (
        "automerge_status=error\n"
        f"automerge_error=Invalid value for {name}: {value!r}. Expected {expected}.\n"
    )


@pytest.mark.parametrize("repo", ["a/b/c", "a/", "/b", "one"])
def test_invalid_repository(repo: str, capsys: pytest.CaptureFixture[str]) -> None:
    """Both components must be present, with exactly one separator."""
    with pytest.raises(SystemExit):
        helper._split_repo(repo)
    assert capsys.readouterr().err == (
        "automerge_status=error\n"
        f"automerge_error=Repository '{repo}' must be in owner/repo form.\n"
    )


def test_partial_event_snapshot() -> None:
    """Missing fields and malformed labels do not discard later valid labels."""
    event: dict[str, JsonValue] = {
        "pull_request": {
            "number": "23",
            "labels": [None, {"name": ""}, {"name": 2}, {"name": "deps"}],
        },
    }
    snapshot = helper._snapshot_from_event(event, "acme/project")
    assert (snapshot.owner, snapshot.repo, snapshot.number) == ("acme", "project", 23)
    assert snapshot.author == ""
    assert snapshot.is_draft is False
    assert snapshot.labels == ("deps",)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({}, "Event payload missing pull_request.number."),
        ({"number": "x"}, "Event payload pull_request.number is not an integer."),
    ],
)
def test_bad_event_number(
    payload: dict[str, JsonValue], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Missing and malformed pull request numbers are distinct diagnostics."""
    with pytest.raises(SystemExit):
        helper._snapshot_from_event({"pull_request": payload}, "owner/repo")
    assert (
        capsys.readouterr().err
        == f"automerge_status=error\nautomerge_error={message}\n"
    )


def test_invalid_event_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreadable payload reports the parser position."""
    path = tmp_path / "event.json"
    path.write_text("!", encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))
    with pytest.raises(SystemExit):
        helper._load_event()
    assert capsys.readouterr().err == (
        "automerge_status=error\nautomerge_error=Failed to parse event payload: "
        "Expecting value: line 1 column 1 (char 0)\n"
    )
