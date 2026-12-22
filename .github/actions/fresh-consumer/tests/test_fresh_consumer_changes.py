"""When a pull request may skip the check, against a real Git repository.

Cargo only lists package files here; nothing resolves a compiler or builds.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import typing as typ
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from fc_changes import pull_request_base, reason_to_skip
from fc_check import Request, check
from fc_fixtures import build_fixture, host_toolchain
from run_fresh_consumer import scratch_parent

if typ.TYPE_CHECKING:
    from fc_fixtures import Fixture

HOST = host_toolchain()

needs_cargo = pytest.mark.skipif(
    HOST is None or HOST.triple < (1, 90, 0) or sys.platform == "win32",
    reason="needs a rustup Cargo that packages a workspace (1.90 or newer)",
)


def _git(directory: Path, *arguments: str) -> str:
    """Run Git in *directory* without the user's configuration."""
    git = shutil.which("git")
    assert git is not None, "Git is required"
    environment = dict(os.environ) | {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@invalid",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@invalid",
    }
    result = subprocess.run(  # noqa: S603,TID251 - builds a fixture repository
        [git, *arguments],
        cwd=directory,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


class Checkout(typ.NamedTuple):
    """The fixture workspace committed once, and that commit."""

    fixture: Fixture
    base: str


@pytest.fixture
def checkout(tmp_path: Path) -> Checkout:
    """Commit the candidate workspace with some documentation beside it."""
    assert HOST is not None, "the module is skipped without a host Cargo"
    fixture = build_fixture(tmp_path, HOST, requirement="1")
    (fixture.workspace / "NOTES.md").write_text("notes\n", encoding="utf-8")
    (fixture.workspace / "Cargo.lock").write_text("", encoding="utf-8")
    _git(fixture.workspace, "init", "--quiet", "--initial-branch=main")
    _git(fixture.workspace, "add", "--all")
    _git(fixture.workspace, "commit", "--quiet", "--message=base")
    return Checkout(fixture, _git(fixture.workspace, "rev-parse", "HEAD"))


def _skip_reason(checkout: Checkout, base: str) -> str | None:
    """Ask whether the workspace's current changes since *base* may be skipped."""
    assert HOST is not None, "the module is skipped without a host Cargo"
    fixture = checkout.fixture
    return reason_to_skip(
        fixture.runtime.cargo(HOST.version),
        fixture.workspace / "Cargo.toml",
        fixture.runtime.work,
        base,
    )


def _change(checkout: Checkout, path: str) -> None:
    """Commit a change to one file of the workspace."""
    target = checkout.fixture.workspace / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write("\n")
    _git(checkout.fixture.workspace, "add", "--all")
    _git(checkout.fixture.workspace, "commit", "--quiet", "--message=change")


@needs_cargo
@pytest.mark.parametrize("path", ["NOTES.md", "docs/guide.md", "Cargo.lock"])
def test_a_change_no_consumer_can_see_is_skipped(checkout: Checkout, path: str) -> None:
    """Documentation and the lockfile are outside every package input."""
    _change(checkout, path)

    assert _skip_reason(checkout, checkout.base) is not None


@needs_cargo
@pytest.mark.parametrize(
    "path",
    [
        "Cargo.toml",
        "core/src/lib.rs",
        "front/consumer/canary.rs",
        "rust-toolchain.toml",
        ".cargo/config.toml",
        ".github/workflows/ci.yml",
    ],
)
def test_a_change_to_a_check_input_runs_the_check(
    checkout: Checkout, path: str
) -> None:
    """Anything that reaches a package or the check's setup is checked."""
    _change(checkout, path)

    assert _skip_reason(checkout, checkout.base) is None


@needs_cargo
def test_a_deleted_file_runs_the_check(checkout: Checkout) -> None:
    """A deleted file is in no package list, so it cannot be ruled out."""
    (checkout.fixture.workspace / "NOTES.md").unlink()

    assert _skip_reason(checkout, checkout.base) is None


@needs_cargo
@pytest.mark.parametrize("base", ["", "0" * 40], ids=["unnamed", "unfetchable"])
def test_an_unknown_change_set_runs_the_check(checkout: Checkout, base: str) -> None:
    """Without a base to compare against, the check runs in full."""
    _change(checkout, "NOTES.md")

    assert _skip_reason(checkout, base) is None


@needs_cargo
def test_a_skipped_check_passes_and_says_why(checkout: Checkout) -> None:
    """The job still reports when there is nothing to check."""
    _change(checkout, "NOTES.md")
    manifest = checkout.fixture.workspace / "Cargo.toml"

    report = check(
        Request("workspace", manifest, base=checkout.base), checkout.fixture.runtime
    )

    assert (report["verdict"], report["libraries"]) == ("pass", [])
    assert "changed files" in report["skipped"]


@pytest.mark.parametrize(
    ("event", "payload", "expected"),
    [
        ("pull_request", {"pull_request": {"base": {"sha": "abc123"}}}, "abc123"),
        ("pull_request", {"pull_request": {}}, ""),
        ("pull_request", {"pull_request": {"base": {"sha": "--all"}}}, ""),
        ("schedule", {}, None),
        ("release", {}, None),
        ("push", {}, None),
    ],
)
def test_only_a_pull_request_has_a_base(
    tmp_path: Path, event: str, payload: object, expected: str | None
) -> None:
    """Release, scheduled and push runs never skip."""
    path = tmp_path / "event.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    environment = {"GITHUB_EVENT_NAME": event, "GITHUB_EVENT_PATH": str(path)}

    assert pull_request_base(environment) == expected


@pytest.mark.parametrize("configured", [False, True], ids=["clean", "configured"])
def test_consumers_build_in_the_runner_temporary_directory(
    tmp_path: Path, *, configured: bool
) -> None:
    """Unless Cargo configuration above it would reach the consumer."""
    runner = tmp_path / "home" / "work" / "_temp"
    runner.mkdir(parents=True)
    if configured:
        (tmp_path / "home" / ".cargo").mkdir()
        (tmp_path / "home" / ".cargo" / "config.toml").touch()

    chosen = scratch_parent({"RUNNER_TEMP": str(runner)})

    assert chosen == (None if configured else str(runner))
