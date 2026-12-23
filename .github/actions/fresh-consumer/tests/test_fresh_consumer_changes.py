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

from fc_changes import Verdict
from fc_changeset import pull_request_decision
from fc_check import Request, check
from fc_fixtures import build_fixture, host_toolchain
from fc_toolchain import Git
from run_fresh_consumer import pull_request_base, scratch_parent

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
    """The fixture workspace committed once, and that commit.

    Attributes
    ----------
    fixture:
        The workspace and runtime.
    base:
        The commit.
    """

    fixture: Fixture
    base: str


@pytest.fixture
def checkout(tmp_path: Path) -> Checkout:
    """Commit the candidate workspace with some documentation beside it.

    Returns
    -------
    Checkout
        The workspace and its commit.
    """
    assert HOST is not None, "the module is skipped without a host Cargo"
    fixture = build_fixture(tmp_path, HOST, requirement="1")
    (fixture.workspace / "NOTES.md").write_text("notes\n", encoding="utf-8")
    (fixture.workspace / "Cargo.lock").write_text("", encoding="utf-8")
    _git(fixture.workspace, "init", "--quiet", "--initial-branch=main")
    _git(fixture.workspace, "add", "--all")
    _git(fixture.workspace, "commit", "--quiet", "--message=base")
    return Checkout(fixture, _git(fixture.workspace, "rev-parse", "HEAD"))


def _verdict(checkout: Checkout, base: str) -> Verdict:
    """Decide on the workspace's current changes since *base*."""
    assert HOST is not None, "the module is skipped without a host Cargo"
    fixture = checkout.fixture
    cargo = fixture.runtime.cargo(HOST.version)
    manifest = fixture.workspace / "Cargo.toml"
    return pull_request_decision(cargo, Git(), manifest, base).verdict


def _change(checkout: Checkout, path: str) -> None:
    """Commit a change to one file of the workspace."""
    target = checkout.fixture.workspace / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write("\n")
    _git(checkout.fixture.workspace, "add", "--all")
    _git(checkout.fixture.workspace, "commit", "--quiet", "--message=change")


@needs_cargo
@pytest.mark.parametrize(
    ("path", "verdict"),
    [
        ("NOTES.md", Verdict.SKIP),
        ("docs/guide.md", Verdict.SKIP),
        ("Cargo.lock", Verdict.SKIP),
        ("Cargo.toml", Verdict.RUN),
        ("core/src/lib.rs", Verdict.RUN),
        ("front/consumer/canary.rs", Verdict.RUN),
        ("rust-toolchain.toml", Verdict.RUN),
        (".cargo/config.toml", Verdict.RUN),
        (".github/workflows/ci.yml", Verdict.RUN),
        (".gitignore", Verdict.RUN),
    ],
)
def test_a_change_runs_the_check_only_if_it_could_matter(
    checkout: Checkout, path: str, verdict: Verdict
) -> None:
    """Documentation and the lockfile are skipped; every input is checked.

    Parameters
    ----------
    checkout:
        The committed workspace.
    path:
        The file changed.
    verdict:
        What the change allows.
    """
    _change(checkout, path)

    assert _verdict(checkout, checkout.base) is verdict, path


@needs_cargo
def test_a_deleted_file_runs_the_check(checkout: Checkout) -> None:
    """A deleted file is in no package list, so it cannot be ruled out.

    Parameters
    ----------
    checkout:
        The committed workspace.
    """
    (checkout.fixture.workspace / "NOTES.md").unlink()

    assert _verdict(checkout, checkout.base) is Verdict.RUN, "checked"


@needs_cargo
@pytest.mark.parametrize("base", ["", "0" * 40], ids=["unnamed", "unfetchable"])
def test_an_unknown_change_set_runs_the_check(checkout: Checkout, base: str) -> None:
    """Without a base to compare against, the check runs in full.

    Parameters
    ----------
    checkout:
        The committed workspace.
    base:
        An unusable base.
    """
    _change(checkout, "NOTES.md")

    assert _verdict(checkout, base) is Verdict.UNKNOWN, base


@needs_cargo
def test_a_shallow_checkout_has_its_base_fetched(
    checkout: Checkout, tmp_path: Path
) -> None:
    """The check fetches the base that a shallow checkout lacks.

    Parameters
    ----------
    checkout:
        The committed workspace.
    tmp_path:
        Where the shallow clone goes.
    """
    _change(checkout, "NOTES.md")
    origin = checkout.fixture.workspace.as_uri()
    _git(tmp_path, "clone", "--quiet", "--depth=1", origin, "shallow")
    manifest = tmp_path / "shallow" / "Cargo.toml"

    report = check(
        Request("workspace", manifest, base=checkout.base), checkout.fixture.runtime
    )

    assert "skipped" in report, "the changes since the base were listed"


@needs_cargo
def test_a_skipped_check_passes_and_says_why(checkout: Checkout) -> None:
    """The job still reports when there is nothing to check.

    Parameters
    ----------
    checkout:
        The committed workspace.
    """
    _change(checkout, "NOTES.md")
    manifest = checkout.fixture.workspace / "Cargo.toml"

    report = check(
        Request("workspace", manifest, base=checkout.base), checkout.fixture.runtime
    )

    assert (report["verdict"], report["libraries"]) == ("pass", []), report
    assert "changed files" in report["skipped"], report["skipped"]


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
    """Release, scheduled and push runs never skip.

    Parameters
    ----------
    tmp_path:
        Holds the event file.
    event:
        The event name.
    payload:
        The event body.
    expected:
        The base read from it.
    """
    path = tmp_path / "event.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    environment = {"GITHUB_EVENT_NAME": event, "GITHUB_EVENT_PATH": str(path)}

    assert pull_request_base(environment) == expected, (event, payload)


@pytest.mark.parametrize("configured", [False, True], ids=["clean", "configured"])
def test_consumers_build_in_the_runner_temporary_directory(
    tmp_path: Path, *, configured: bool
) -> None:
    """Unless Cargo configuration above it would reach the consumer.

    Parameters
    ----------
    tmp_path:
        Holds the runner tree.
    configured:
        Whether the home has Cargo configuration.
    """
    runner = tmp_path / "home" / "work" / "_temp"
    runner.mkdir(parents=True)
    if configured:
        (tmp_path / "home" / ".cargo").mkdir()
        (tmp_path / "home" / ".cargo" / "config.toml").touch()

    chosen = scratch_parent({"RUNNER_TEMP": str(runner)})

    assert chosen == (None if configured else str(runner)), configured
