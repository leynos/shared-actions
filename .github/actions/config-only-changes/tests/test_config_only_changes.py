"""Behaviour tests for the ``config-only-changes`` action script.

The classifier tests give ``decide`` a changed-file list and check the
decision: which lists are config-only, which events can skip, and every case
that must fail open. The glob table checks the translation of ``*``, ``**`` and
``?``. The subprocess tests run the script as the action's step does, with a
fake ``gh`` on ``PATH`` that records its arguments and serves a ``--slurp``
page list, and check the published ``GITHUB_OUTPUT`` names against the ones
``action.yml`` reads. The fake ``gh`` is a POSIX script, so those tests skip on
Windows.
"""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
import typing as typ
from pathlib import Path

import pytest

if typ.TYPE_CHECKING:
    from types import ModuleType

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "config_only_changes.py"


def _load() -> ModuleType:
    """Import the script as a module."""
    spec = importlib.util.spec_from_file_location("config_only_changes", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load()
PR_ENV = {"EVENT_NAME": "pull_request", "REPOSITORY": "o/r", "PR_NUMBER": "7"}


def _decide(files: list[str], **extra: str) -> tuple[bool, str]:
    """Run the decision for a pull request that changes the given files."""
    decision = mod.decide({**PR_ENV, **extra}, fetch=lambda _repo, _number: files)
    return decision.config_only, decision.reason


@pytest.mark.parametrize(
    "files",
    [
        [".github/dependabot.yml"],
        [".github/ISSUE_TEMPLATE/bug.md", ".github/ISSUE_TEMPLATE/config.yml"],
        [".github/PULL_REQUEST_TEMPLATE.md"],
        ["CODEOWNERS", ".github/FUNDING.yml", ".coderabbit.yaml"],
        [".github/dependabot.yml", ".github/CODEOWNERS"],
    ],
)
def test_config_only_changes_skip(files: list[str]) -> None:
    """A pull request touching only config-only files is config-only.

    Parameters
    ----------
    files : list[str]
        Changed paths, all on the default list.
    """
    assert _decide(files) == (True, "all-config-only")


@pytest.mark.parametrize(
    "files",
    [
        ["src/lib.rs"],
        [".github/dependabot.yml", "Cargo.lock"],
        [".github/workflows/ci.yml"],
        [".github/dependabot.yml", ".github/workflows/ci.yml"],
        ["docs/CODEOWNERS.md"],
        [".github/ISSUE_TEMPLATE"],
        ["x/.github/dependabot.yml"],
    ],
)
def test_any_other_file_runs_everything(files: list[str]) -> None:
    """One file outside the list makes the whole pull request run.

    Parameters
    ----------
    files : list[str]
        Changed paths, at least one off the default list.
    """
    assert _decide(files) == (False, "has-other-changes")


def test_a_rename_out_of_a_code_path_counts_its_old_name() -> None:
    """A file renamed into a config path still reports where it came from."""
    assert _decide([".github/FUNDING.yml", "src/old_name.rs"])[0] is False


@pytest.mark.parametrize("event", ["push", "workflow_dispatch", "schedule", ""])
def test_only_a_pull_request_can_skip(event: str) -> None:
    """Pushes and manual runs always run the full pipeline.

    Parameters
    ----------
    event : str
        The triggering event name.
    """
    decision = mod.decide(
        {**PR_ENV, "EVENT_NAME": event},
        fetch=lambda _r, _n: pytest.fail("a non-PR event must not read files"),
    )
    assert (decision.config_only, decision.reason) == (False, "not-a-pull-request")


def test_an_empty_file_list_fails_open() -> None:
    """No changed files proves nothing, so the pipeline runs."""
    assert _decide([]) == (False, "no-changed-files")


def test_a_truncated_file_list_fails_open() -> None:
    """A list at the API's limit may be truncated, so it cannot prove config-only."""
    files = [".github/dependabot.yml"] * mod.FILE_LIST_LIMIT
    assert _decide(files) == (False, "too-many-files")


def test_a_failed_file_read_fails_open() -> None:
    """An unreadable file list runs the pipeline instead of skipping it."""

    def broken(_repo: str, _number: str) -> list[str]:
        """Fail as an unreadable file list does."""
        message = "boom"
        raise mod.FileListUnavailableError(message)

    decision = mod.decide(PR_ENV, fetch=broken)
    assert (decision.config_only, decision.reason) == (False, "file-list-unavailable")


def test_a_repository_can_replace_the_list() -> None:
    """An explicit list replaces the default rather than extending it."""
    custom = {"CONFIG_ONLY_PATHS": "docs/**\n# a comment\n\n"}
    assert _decide(["docs/a/b.md"], **custom) == (True, "all-config-only")
    assert _decide([".github/dependabot.yml"], **custom)[0] is False


def test_a_repository_can_extend_the_list() -> None:
    """Extra patterns add to the default list."""
    extra = {"EXTRA_PATHS": "renovate.json"}
    assert _decide(["renovate.json", "CODEOWNERS"], **extra)[0] is True
    assert _decide(["renovate.json", "src/a.rs"], **extra)[0] is False


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("a/*", "a/b", True),
        ("a/*", "a/b/c", False),
        ("a/**", "a/b/c", True),
        ("a/**/c", "a/b/x/c", True),
        ("a?c", "abc", True),
        ("a?c", "a/c", False),
        ("a.b", "axb", False),
    ],
)
def test_glob_translation(pattern: str, path: str, expected: bool) -> None:  # noqa: FBT001
    """Globs keep ``*`` inside a segment, let ``**`` cross, and escape dots.

    Parameters
    ----------
    pattern : str
        The glob.
    path : str
        The path to match.
    expected : bool
        Whether the glob matches the whole path.
    """
    assert mod.matches_any(path, [pattern]) is expected


def _fake_gh(directory: Path, pages: list[list[dict[str, str]]]) -> None:
    """Install a ``gh`` that prints the given pages as ``--slurp`` JSON."""
    script = directory / "gh"
    body = json.dumps(pages)
    script.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$*\" > \"$0.args\"\ncat <<'EOF'\n{body}\nEOF\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)


def _run_script(
    tmp_path: Path, pages: list[list[dict[str, str]]], event: str = "pull_request"
) -> dict[str, str]:
    """Run the script as the action does and return what it publishes."""
    _fake_gh(tmp_path, pages)
    output = tmp_path / "out"
    env = {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "EVENT_NAME": event,
        "REPOSITORY": "o/r",
        "PR_NUMBER": "7",
        "GITHUB_OUTPUT": str(output),
    }
    subprocess.run(  # noqa: S603,TID251 - fixed argv, test-only
        [sys.executable, str(SCRIPT)], env=env, check=True, capture_output=True
    )
    return dict(line.split("=", 1) for line in output.read_text().splitlines())


@pytest.mark.skipif(
    sys.platform == "win32", reason="the fake gh is a POSIX shell script"
)
def test_the_script_publishes_both_outputs(tmp_path: Path) -> None:
    """The script publishes the output names that ``action.yml`` reads.

    Parameters
    ----------
    tmp_path : Path
        Holds the fake ``gh`` and the output file.
    """
    published = _run_script(tmp_path, [[{"filename": ".github/dependabot.yml"}]])
    assert published == {"config_only": "true", "reason": "all-config-only"}


def test_the_action_reads_the_outputs_the_script_writes() -> None:
    """Every step output the script writes is read back by ``action.yml``."""
    text = (SCRIPT.parent.parent / "action.yml").read_text(encoding="utf-8")
    for name in ("config_only", "reason"):
        assert f"steps.classify.outputs.{name}" in text


def test_the_script_fails_open_when_gh_is_missing(tmp_path: Path) -> None:
    """With no readable file list the script still exits 0 and runs everything.

    Parameters
    ----------
    tmp_path : Path
        An empty ``PATH`` entry, so ``gh`` cannot be found.
    """
    output = tmp_path / "out"
    env = {
        "PATH": str(tmp_path),
        "EVENT_NAME": "pull_request",
        "REPOSITORY": "o/r",
        "PR_NUMBER": "7",
        "GITHUB_OUTPUT": str(output),
    }
    subprocess.run(  # noqa: S603,TID251 - fixed argv, test-only
        [sys.executable, str(SCRIPT)], env=env, check=True, capture_output=True
    )
    assert "config_only=false" in output.read_text()


@pytest.mark.skipif(
    sys.platform == "win32", reason="the fake gh is a POSIX shell script"
)
def test_a_rename_reaches_classification_from_the_retrieved_list(
    tmp_path: Path,
) -> None:
    """A file renamed into a config path still counts its old code path.

    Parameters
    ----------
    tmp_path : Path
        Holds the fake ``gh`` and the output file.
    """
    pages = [[{"filename": ".github/FUNDING.yml", "previous_filename": "src/old.rs"}]]
    published = _run_script(tmp_path, pages)
    assert published == {"config_only": "false", "reason": "has-other-changes"}


@pytest.mark.skipif(
    sys.platform == "win32", reason="the fake gh is a POSIX shell script"
)
def test_a_filename_with_a_newline_stays_one_path(tmp_path: Path) -> None:
    """One filename holding a newline is not read as two matching paths.

    Parameters
    ----------
    tmp_path : Path
        Holds the fake ``gh`` and the output file.
    """
    pages = [[{"filename": ".github/dependabot.yml\nCODEOWNERS"}]]
    published = _run_script(tmp_path, pages)
    assert published["config_only"] == "false"


@pytest.mark.parametrize(
    "files",
    [
        [".github/workflows/ci.yml"],
        [".github/actions/setup/action.yml"],
        [".github/dependabot.yml", ".github/workflows/release.yml"],
    ],
)
def test_workflow_and_action_files_are_never_config_only(files: list[str]) -> None:
    """A broad caller pattern cannot make a workflow change config-only.

    Parameters
    ----------
    files : list[str]
        Changed paths that include a workflow or action file.
    """
    broad = {"CONFIG_ONLY_PATHS": ".github/**", "EXTRA_PATHS": ".github/**"}
    assert _decide(files, **broad) == (False, "has-other-changes")


@pytest.mark.skipif(
    sys.platform == "win32", reason="the fake gh is a POSIX shell script"
)
def test_the_script_asks_for_every_page_of_the_pull_requests_files(
    tmp_path: Path,
) -> None:
    """The retrieval requests the paginated, slurped files endpoint.

    Parameters
    ----------
    tmp_path : Path
        Holds the fake ``gh`` and the arguments it records.
    """
    _run_script(tmp_path, [[{"filename": "CODEOWNERS"}]])
    arguments = (tmp_path / "gh.args").read_text().split()
    assert arguments[:3] == ["api", "--paginate", "--slurp"]
    assert arguments[3] == "repos/o/r/pulls/7/files"


@pytest.mark.skipif(
    sys.platform == "win32", reason="the fake gh is a POSIX shell script"
)
def test_the_script_fails_open_when_gh_exits_non_zero(tmp_path: Path) -> None:
    """A failing ``gh`` runs the full pipeline instead of skipping it.

    Parameters
    ----------
    tmp_path : Path
        Holds the failing fake ``gh``.
    """
    failing = tmp_path / "gh"
    failing.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    failing.chmod(failing.stat().st_mode | stat.S_IEXEC)
    output = tmp_path / "out"
    env = {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "EVENT_NAME": "pull_request",
        "REPOSITORY": "o/r",
        "PR_NUMBER": "7",
        "GITHUB_OUTPUT": str(output),
    }
    subprocess.run(  # noqa: S603,TID251 - fixed argv, test-only
        [sys.executable, str(SCRIPT)], env=env, check=True, capture_output=True
    )
    assert "reason=file-list-unavailable" in output.read_text()


@pytest.mark.parametrize(
    "path",
    [".github/workflows/a\nb.yml", ".github/actions/x/a\nb.yml"],
)
def test_a_path_with_a_newline_cannot_slip_past_the_always_code_rule(path: str) -> None:
    """A newline in a workflow or action path is still a workflow or action path.

    Parameters
    ----------
    path : str
        A path under ``.github/workflows`` or ``.github/actions`` that holds a
        newline.
    """
    broad = {"CONFIG_ONLY_PATHS": ".github/**"}
    assert _decide([path], **broad) == (False, "has-other-changes")
