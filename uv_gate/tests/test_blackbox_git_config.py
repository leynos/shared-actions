"""Which steps see the caller's Git configuration, and which do not."""

from __future__ import annotations

import os
import shutil
import subprocess
import typing as typ

import pytest
from _harness import Harness, fixture_text, response, rule

import uv_gate

if typ.TYPE_CHECKING:
    from pathlib import Path

GLOBAL_CONFIG = (
    "[user]\n\tname = Caller\n"
    '[url "file:///elsewhere/"]\n\tinsteadOf = https://example.invalid/\n'
)


def _seen(harness: Harness, args: list[str], rules: list) -> list[dict]:
    """Run the helper with a global Git configuration; return uv's calls."""
    (harness.home / ".gitconfig").write_text(GLOBAL_CONFIG, encoding="utf-8")
    return harness.run(args, rules).uv_calls()


def test_every_fetching_step_ignores_a_global_rewrite(harness: Harness) -> None:
    """The offline sync and its online retry resolve the source as written."""
    calls = _seen(
        harness,
        ["prepare"],
        [
            rule(
                ["sync", "--locked", "--offline"],
                response(1, fixture_text("cache_miss")),
            ),
            rule(["sync", "--locked"], response(0), without=("--offline",)),
        ],
    )
    assert len(calls) == 2, calls
    for call in calls:
        assert "insteadof" not in call["git_config"].lower(), call["git_config"].lower()
        assert "user.name" not in call["git_config"], call["git_config"]


def test_the_run_command_sees_the_callers_configuration(harness: Harness) -> None:
    """A test suite run through the gate keeps the caller's identity."""
    (call,) = _seen(harness, ["run", "--", "pytest"], [rule(["run"], response(0))])
    assert "user.name=Caller" in call["git_config"], call["git_config"]


def test_the_tool_probe_is_isolated_and_its_command_is_not(harness: Harness) -> None:
    """Only the step that may fetch is cut off from global configuration."""
    probe, command = _seen(
        harness,
        ["tool", "--from", "ruff==1", "--", "ruff"],
        [rule(["tool", "run"], response(0))],
    )
    assert "user.name" not in probe["git_config"], probe["git_config"]
    assert "user.name=Caller" in command["git_config"], command["git_config"]


def test_safe_directory_still_reaches_a_fetching_step(harness: Harness) -> None:
    """A build in a repository owned by someone else can still ask Git."""
    git_env = {"HOME": str(harness.home), "PATH": "/usr/bin:/bin"}
    init = subprocess.Popen(  # noqa: S603  # fixed argv, test-only
        ["git", "init", "-q", str(harness.repo)],  # noqa: S607  # found on PATH
        env=git_env,
    )
    assert init.wait() == 0, "git init failed"
    foreign = {"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"}
    rules = [rule(["sync"], response(0))]

    # An empty value clears whatever the machine's system config trusts.
    config = harness.home / ".gitconfig"
    config.write_text("[safe]\n\tdirectory =\n", encoding="utf-8")
    harness.run(["prepare"], rules, env=foreign)
    config.write_text(
        f"[safe]\n\tdirectory =\n\tdirectory = {harness.repo}\n", encoding="utf-8"
    )
    result = harness.run(["prepare"], rules, env=foreign)

    refused, trusted = result.uv_calls()
    assert refused["git_status"] == "", "Git trusted a repository nobody listed"
    assert trusted["git_status"].strip() == ".git", (
        "the listed directory was not trusted"
    )


def test_unreadable_git_settings_are_reported_and_stop_nothing(
    harness: Harness,
) -> None:
    """A broken global configuration is named, and the sync still runs."""
    (harness.home / ".gitconfig").write_text("[broken\n", encoding="utf-8")
    result = harness.run(["prepare"], [rule(["sync"], response(0))])
    assert result.status == 0, result.stderr
    assert "cannot read safe.directory" in result.stderr, result.stderr
    assert "exited with status" in result.stderr, result.stderr


def test_a_refused_credential_is_blamed_on_isolation_only_when_fetching(
    harness: Harness,
) -> None:
    """``run`` keeps the caller's credential helper, so it must not say otherwise."""
    failure = response(1, fixture_text("auth_missing_repo"))
    fetch = harness.run(["prepare"], [rule(["sync"], failure)])
    assert "credential helper" in fetch.stderr, fetch.stderr
    ran = harness.run(["run", "--", "pytest"], [rule(["run"], failure)])
    assert "uv-gate: auth:" in ran.stderr, ran.stderr
    assert "credential helper" not in ran.stderr, ran.stderr


def test_a_trusted_directory_that_is_not_utf8_stops_nothing(harness: Harness) -> None:
    """A path Python cannot decode is reported, not raised as a traceback."""
    (harness.home / ".gitconfig").write_bytes(b"[safe]\n\tdirectory = /caf\xe9\n")
    result = harness.run(["prepare"], [rule(["sync"], response(0))])
    assert result.status == 0, result.stderr
    assert "cannot read safe.directory" in result.stderr, result.stderr


@pytest.mark.parametrize("variable", ["GIT_DIR", "GIT_CONFIG"])
def test_an_inherited_repository_cannot_widen_trust(
    tmp_path: Path, variable: str
) -> None:
    """The trust query reads global and system settings only."""
    git = shutil.which("git")
    assert git, "this test needs Git"
    repository = tmp_path / "other"
    for directory in ("objects", "refs"):
        (repository / ".git" / directory).mkdir(parents=True)
    (repository / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    config = repository / ".git" / "config"
    config.write_text("[safe]\n\tdirectory = /planted\n")
    target = config if variable == "GIT_CONFIG" else config.parent
    env = {
        "PATH": git.rpartition(os.sep)[0],
        "HOME": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
        variable: str(target),
    }
    assert uv_gate.safe_directories(env) == [], "the planted value was read"
