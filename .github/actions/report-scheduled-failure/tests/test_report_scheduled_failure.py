"""Behaviour tests for the ``report-scheduled-failure`` action script.

Most tests run ``report`` against an in-memory repository that keeps issues and
comments between runs, so each one reads as a sequence of nightly results. The
subprocess tests run the script as the action's step does, with a fake ``gh``
on ``PATH`` that records the request it is given. That fake is a POSIX script,
so those tests skip on Windows.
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

SCRIPT = (
    Path(__file__).resolve().parent.parent / "scripts" / "report_scheduled_failure.py"
)


def _load() -> ModuleType:
    """Import the script as a module."""
    spec = importlib.util.spec_from_file_location("report_scheduled_failure", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load()


def _needs(**results: str) -> str:
    """Return a ``toJSON(needs)`` document with the given job results."""
    return json.dumps({job: {"result": r, "outputs": {}} for job, r in results.items()})


def _env(run: int = 1, **overrides: str) -> dict[str, str]:
    """Return the step environment for a failed scheduled run."""
    return {
        "LANE": "mutation-testing",
        "NEEDS": _needs(mutation="failure"),
        "TITLE": "",
        "INCLUDE_CANCELLED": "false",
        "EVENT_NAME": "schedule",
        "REPOSITORY": "o/r",
        "WORKFLOW": "Mutation testing",
        "RUN_ID": str(run),
        "RUN_ATTEMPT": "1",
        "SHA": "a" * 40,
        "SERVER_URL": "https://github.com",
        **overrides,
    }


class Repository:
    """An in-memory stand-in for a repository's issues."""

    def __init__(self) -> None:
        """Start with no issues."""
        self.issues: list[dict[str, typ.Any]] = []
        self.comments: dict[int, list[dict[str, str]]] = {}

    def add(self, body: str, **fields: object) -> dict[str, typ.Any]:
        """Open an issue, by default as the Actions bot."""
        issue = {
            "number": len(self.issues) + 1,
            "title": "",
            "body": body,
            "state": "open",
            "user": {"login": "github-actions[bot]"},
            "author_association": "NONE",
            **fields,
        }
        self.issues.append(issue)
        self.comments[issue["number"]] = []
        return issue

    def api(self, path: str, fields: dict[str, str] | None) -> typ.Any:  # noqa: ANN401
        """Answer the four requests the script makes."""
        parts = path.split("?")[0].split("/")
        assert parts[:4] == ["repos", "o", "r", "issues"]
        if len(parts) == 4:
            if fields is None:
                return [i for i in self.issues if i["state"] == "open"]
            return self.add(fields["body"], title=fields["title"])
        posts = self.comments[int(parts[4])]
        if fields is None:
            return posts
        posts.append(fields)
        return fields

    def run(self, env: dict[str, str]) -> tuple[str, int | None]:
        """Report one run against this repository."""
        outcome = mod.report(env, api=self.api, now="2026-12-23 04:35 UTC")
        return outcome.action, outcome.issue_number


@pytest.fixture
def repository() -> Repository:
    """Provide a repository with no issues."""
    return Repository()


def test_failures_share_an_issue_until_it_is_closed(repository: Repository) -> None:
    """Open on the first failure, comment on the next, reopen nothing.

    Parameters
    ----------
    repository : Repository
        Keeps the issues between runs.
    """
    assert repository.run(_env(1)) == ("created", 1)
    assert repository.run(_env(2)) == ("commented", 1)
    assert "/actions/runs/2/attempts/1" in repository.comments[1][0]["body"]

    repository.issues[0]["state"] = "closed"
    assert repository.run(_env(3)) == ("created", 2)
    assert repository.run(_env(4)) == ("commented", 2)
    assert len(repository.comments[1]) == 1


def test_each_lane_has_its_own_issue(repository: Repository) -> None:
    """Two lanes that fail do not share an issue, even when one key extends the other.

    Parameters
    ----------
    repository : Repository
        Keeps the issues between runs.
    """
    assert repository.run(_env(1, LANE="audit")) == ("created", 1)
    assert repository.run(_env(2, LANE="audit-python")) == ("created", 2)
    assert repository.run(_env(3, LANE="audit")) == ("commented", 1)


def test_one_attempt_is_reported_once(repository: Repository) -> None:
    """A repeated report of one attempt adds nothing; a new attempt does.

    Parameters
    ----------
    repository : Repository
        Keeps the issues between runs.
    """
    repository.run(_env(1))
    assert repository.run(_env(1)) == ("already-reported", 1)
    assert repository.run(_env(1, RUN_ATTEMPT="2")) == ("commented", 1)
    assert repository.run(_env(1, RUN_ATTEMPT="2")) == ("already-reported", 1)


@pytest.mark.parametrize(
    ("overrides", "action"),
    [
        ({"EVENT_NAME": "workflow_dispatch"}, "not-scheduled"),
        ({"EVENT_NAME": "pull_request"}, "not-scheduled"),
        ({"NEEDS": _needs(mutation="success")}, "no-failure"),
        ({"NEEDS": _needs(mutation="skipped")}, "no-failure"),
        ({"NEEDS": _needs(mutation="cancelled")}, "no-failure"),
    ],
)
def test_other_results_leave_the_issues_alone(
    repository: Repository, overrides: dict[str, str], action: str
) -> None:
    """Only a job that failed on schedule is reported.

    Parameters
    ----------
    repository : Repository
        Must still hold no issues afterwards.
    overrides : dict[str, str]
        What differs from a failed scheduled run.
    action : str
        The expected outcome.
    """
    assert repository.run(_env(1, **overrides)) == (action, None)
    assert repository.issues == []


def test_a_cancelled_job_is_reported_on_request(repository: Repository) -> None:
    """A lane that can reach its time limit opts in to cancelled jobs.

    Parameters
    ----------
    repository : Repository
        Receives the issue.
    """
    env = _env(1, NEEDS=_needs(loom="cancelled"), INCLUDE_CANCELLED="true")
    assert repository.run(env) == ("created", 1)


def test_the_issue_names_the_failed_jobs_and_the_run(repository: Repository) -> None:
    """A reader can reach the run from the issue and see which jobs failed.

    Parameters
    ----------
    repository : Repository
        Receives the issue.
    """
    repository.run(_env(9, NEEDS=_needs(kani="failure", loom="success")))
    issue = repository.issues[0]
    assert issue["title"] == "Scheduled run failed: mutation-testing"
    assert "https://github.com/o/r/actions/runs/9/attempts/1" in issue["body"]
    assert "`kani`" in issue["body"]
    assert "`loom`" not in issue["body"]


@pytest.mark.parametrize(
    ("fields", "adopted"),
    [
        ({"user": {"login": "someone"}, "author_association": "NONE"}, False),
        ({"user": {"login": "someone"}, "author_association": "CONTRIBUTOR"}, False),
        ({"user": {"login": "someone"}, "author_association": "OWNER"}, True),
        ({"pull_request": {}}, False),
    ],
)
def test_only_a_trusted_issue_can_hold_the_marker(
    repository: Repository, fields: dict[str, object], *, adopted: bool
) -> None:
    """A maintainer can adopt an existing issue; a stranger cannot capture reports.

    Parameters
    ----------
    repository : Repository
        Holds one issue that already carries the lane marker.
    fields : dict[str, object]
        Who opened that issue, or that it is a pull request.
    adopted : bool
        Whether the failure should be added to it.
    """
    repository.add(mod.lane_marker("mutation-testing"), **fields)
    expected = ("commented", 1) if adopted else ("created", 2)
    assert repository.run(_env(1)) == expected


@pytest.mark.parametrize("lane", ["", "Audit", "a b", "a--b", "a-->", "-a", "a\n"])
def test_an_unusable_lane_is_refused(repository: Repository, lane: str) -> None:
    """A lane that could break or blur the marker is an error.

    Parameters
    ----------
    repository : Repository
        Must not be written to.
    lane : str
        The lane key.
    """
    with pytest.raises(mod.ReportError, match="lane must be"):
        repository.run(_env(1, LANE=lane))
    assert repository.issues == []


@pytest.mark.parametrize("needs", ["", "{}", "[]", "null", '{"a": 1}', '{"a": {}}'])
def test_unusable_needs_are_refused(repository: Repository, needs: str) -> None:
    """A caller that forgot ``needs`` hears about it instead of reporting nothing.

    Parameters
    ----------
    repository : Repository
        Must not be written to.
    needs : str
        The ``needs`` input.
    """
    with pytest.raises(mod.ReportError, match="needs"):
        repository.run(_env(1, NEEDS=needs))


def _run_script(tmp_path: Path, gh: str) -> subprocess.CompletedProcess[str]:
    """Run the script as the action does, with ``gh`` as the given shell body."""
    script = tmp_path / "gh"
    script.write_text(f"#!/bin/sh\n{gh}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    env = {
        **_env(7),
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_OUTPUT": str(tmp_path / "out"),
        "SENT": str(tmp_path / "sent"),
    }
    return subprocess.run(  # noqa: S603,TID251 - fixed argv, test-only
        [sys.executable, str(SCRIPT)],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="the fake gh is a POSIX shell script"
)


@posix_only
def test_the_script_sends_the_issue_and_publishes_outputs(tmp_path: Path) -> None:
    """The created issue is sent as JSON and its number is published.

    Parameters
    ----------
    tmp_path : Path
        Holds the fake ``gh``, the request and the output file.
    """
    gh = (
        'case "$*" in\n'
        '*"--method POST"*) cat > "$SENT"; echo \'{"number": 12}\' ;;\n'
        "*) echo '[[]]' ;;\n"
        "esac"
    )
    result = _run_script(tmp_path, gh)
    assert result.returncode == 0, result.stderr
    sent = json.loads((tmp_path / "sent").read_text(encoding="utf-8"))
    assert mod.lane_marker("mutation-testing") in sent["body"]
    published = (tmp_path / "out").read_text(encoding="utf-8").splitlines()
    assert published == ["action=created", "issue_number=12"]


@posix_only
def test_a_refused_request_fails_the_step(tmp_path: Path) -> None:
    """A missing permission is an error that repeats what GitHub said.

    Parameters
    ----------
    tmp_path : Path
        Holds the fake ``gh``.
    """
    result = _run_script(tmp_path, "echo 'HTTP 403: not accessible' >&2; exit 1")
    assert result.returncode == 1
    assert "HTTP 403: not accessible" in result.stderr
    assert not (tmp_path / "out").exists()
