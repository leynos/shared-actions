"""Behaviour tests for the ``report-scheduled-failure`` action script.

Most tests run ``report`` against an in-memory repository that keeps issues and
comments between runs, so each one reads as a sequence of nightly results. The
subprocess tests run the script as the action's step does, with a fake ``gh``
on ``PATH`` that records the request it is given. That fake is a POSIX script,
so those tests skip on Windows.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import typing as typ
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from types import ModuleType

SCRIPT = (
    Path(__file__).resolve().parent.parent / "scripts" / "report_scheduled_failure.py"
)


def _load() -> ModuleType:
    """Import the script as a module."""
    spec = importlib.util.spec_from_file_location("report_scheduled_failure", SCRIPT)
    assert spec is not None, "the script should be importable"
    assert spec.loader is not None, "the script should have a loader"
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
    """An in-memory stand-in for a repository's issues.

    Attributes
    ----------
    issues : list[dict[str, Any]]
        Every issue ever opened, as the REST API describes it.
    comments : dict[int, list[dict[str, Any]]]
        Each issue's comments, by issue number.
    """

    def __init__(self) -> None:
        """Start with no issues."""
        self.issues: list[dict[str, typ.Any]] = []
        self.comments: dict[int, list[dict[str, typ.Any]]] = {}

    def add(self, body: str, **fields: object) -> dict[str, typ.Any]:
        """Open an issue, by default as the Actions bot.

        Parameters
        ----------
        body : str
            The issue body.
        **fields : object
            REST fields to set or replace, such as ``user``.

        Returns
        -------
        dict[str, Any]
            The stored issue.
        """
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

    def _comments_at(self, path: str) -> list[dict[str, typ.Any]] | None:
        """Return the comment list a path names, or ``None`` for the issues."""
        parts = path.split("/")
        assert parts[:4] == ["repos", "o", "r", "issues"], f"unexpected path {path}"
        return self.comments[int(parts[4])] if len(parts) > 4 else None

    def read(self, path: str) -> list[typ.Any]:
        """List every issue, open or closed, or one issue's comments.

        Parameters
        ----------
        path : str
            The REST path the script asks for.

        Returns
        -------
        list[Any]
            The matching items.
        """
        comments = self._comments_at(path)
        return self.issues if comments is None else comments

    def create(self, path: str, fields: dict[str, str]) -> dict[str, typ.Any]:
        """Open an issue, or comment on one, as the Actions bot.

        Parameters
        ----------
        path : str
            The REST path the script posts to.
        fields : dict[str, str]
            The fields it sends.

        Returns
        -------
        dict[str, Any]
            The stored issue or comment.
        """
        comments = self._comments_at(path)
        if comments is None:
            return self.add(fields["body"], title=fields["title"])
        comment = {**fields, "user": {"login": mod.BOT_LOGIN}}
        comments.append(comment)
        return comment

    def run(self, env: dict[str, str]) -> tuple[str, int | None]:
        """Report one run against this repository.

        Parameters
        ----------
        env : dict[str, str]
            The step environment.

        Returns
        -------
        tuple[str, int or None]
            The action taken and the issue number.
        """
        store = mod.IssueStore(self.read, self.create)
        outcome = mod.report(
            env, store, dt.datetime(2026, 12, 23, 4, 35, tzinfo=dt.UTC)
        )
        return outcome.action, outcome.issue_number


@pytest.fixture
def repository() -> Repository:
    """Provide a repository with no issues.

    Returns
    -------
    Repository
        A new repository for each test.
    """
    return Repository()


def test_failures_share_an_issue_until_it_is_closed(repository: Repository) -> None:
    """Open on the first failure, comment on the next, reopen nothing.

    Parameters
    ----------
    repository : Repository
        Keeps the issues between runs.
    """
    assert repository.run(_env(1)) == ("created", 1), "the first failure opens"
    assert repository.run(_env(2)) == ("commented", 1), "the second comments"
    comment = repository.comments[1][0]["body"]
    assert "/actions/runs/2/attempts/1" in comment, "the comment links its run"

    repository.issues[0]["state"] = "closed"
    assert repository.run(_env(3)) == ("created", 2), "a closed issue is not reused"
    assert repository.run(_env(4)) == ("commented", 2), "later failures follow it"
    assert len(repository.comments[1]) == 1, "the closed issue is left alone"


def test_each_lane_has_its_own_issue(repository: Repository) -> None:
    """Two lanes that fail do not share an issue, even when one key extends the other.

    Parameters
    ----------
    repository : Repository
        Keeps the issues between runs.
    """
    outcomes = [
        repository.run(_env(run, LANE=lane))
        for run, lane in enumerate(["audit", "audit-python", "audit"], start=1)
    ]
    expected = [("created", 1), ("created", 2), ("commented", 1)]
    assert outcomes == expected, "each lane keeps to its own issue"


def test_one_attempt_is_reported_once(repository: Repository) -> None:
    """A repeated report of one attempt adds nothing; a new attempt does.

    Parameters
    ----------
    repository : Repository
        Keeps the issues between runs.
    """
    repository.run(_env(1))
    second = _env(1, RUN_ATTEMPT="2")
    assert repository.run(_env(1)) == ("already-reported", 1), "found in the issue"
    assert repository.run(second) == ("commented", 1), "a new attempt is new evidence"
    assert repository.run(second) == ("already-reported", 1), "found in a comment"


@pytest.mark.parametrize(
    ("association", "action"),
    [("NONE", "commented"), ("COLLABORATOR", "already-reported")],
)
def test_an_attempt_marker_counts_only_from_a_trusted_author(
    repository: Repository, association: str, action: str
) -> None:
    """A stranger who copies an attempt marker cannot suppress the report.

    Parameters
    ----------
    repository : Repository
        Holds an open issue with a person's comment that carries the marker.
    association : str
        That person's association with the repository.
    action : str
        What the reporter should do.
    """
    repository.run(_env(1))
    comment = {
        "body": "<!-- scheduled-failure run=2 attempt=1 -->",
        "user": {"login": "someone"},
        "author_association": association,
    }
    repository.comments[1].append(comment)
    assert repository.run(_env(2)) == (action, 1), "trust decides whether it counts"


def _lane_issues(repository: Repository, lane: str) -> list[dict[str, typ.Any]]:
    """Return every issue a lane has opened."""
    marker = mod.lane_marker(lane)
    return [issue for issue in repository.issues if marker in issue["body"]]


def _open_issues(repository: Repository, lane: str) -> list[dict[str, typ.Any]]:
    """Return a lane's open issues."""
    return [i for i in _lane_issues(repository, lane) if i["state"] == "open"]


def _close(repository: Repository, lane: str) -> None:
    """Close a lane's open issue, if it has one."""
    for issue in _open_issues(repository, lane):
        issue["state"] = "closed"


def _recorded_runs(repository: Repository, lane: str) -> list[int]:
    """Return the runs a lane's issues and comments record, in order."""
    posts = [
        post
        for issue in _lane_issues(repository, lane)
        for post in [issue, *repository.comments[issue["number"]]]
    ]
    return [int(run) for p in posts for run in re.findall(r"run=(\d+)", p["body"])]


@given(
    events=st.lists(
        st.tuples(st.sampled_from(["a", "a-b"]), st.sampled_from(["fail", "close"])),
        max_size=12,
    )
)
def test_every_failure_is_recorded_in_one_open_issue_per_lane(
    events: list[tuple[str, str]],
) -> None:
    """Whatever is closed and when, a lane has one open issue and loses nothing.

    Parameters
    ----------
    events : list[tuple[str, str]]
        Failures of two lanes, and closures of a lane's open issue, in order.
    """
    repository = Repository()
    failed: dict[str, list[int]] = {"a": [], "a-b": []}
    for run, (lane, event) in enumerate(events, start=1):
        if event == "close":
            _close(repository, lane)
            continue
        repository.run(_env(run, LANE=lane))
        failed[lane].append(run)
        assert len(_open_issues(repository, lane)) == 1, "one open issue per lane"
    recorded = {lane: _recorded_runs(repository, lane) for lane in failed}
    assert recorded == failed, "each failure is recorded once, in its own lane"


def test_a_displaced_report_still_leaves_an_issue(repository: Repository) -> None:
    """Dropping a waiting report between two failures loses only its comment.

    GitHub cancels an older waiting job in a concurrency group. The README's
    condition admits failed runs only, so the reports around it are failures.

    Parameters
    ----------
    repository : Repository
        Sees runs 1 and 3; the report for run 2 was cancelled while it waited.
    """
    outcomes = [repository.run(_env(run)) for run in (1, 3)]
    assert outcomes == [("created", 1), ("commented", 1)], "the lane keeps its issue"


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
    assert repository.run(_env(1, **overrides)) == (action, None), "nothing to report"
    assert repository.issues == [], "no issue is opened"


def test_a_cancelled_job_is_reported_on_request(repository: Repository) -> None:
    """A lane that can reach its time limit opts in to cancelled jobs.

    Parameters
    ----------
    repository : Repository
        Receives the issue.
    """
    env = _env(1, NEEDS=_needs(loom="cancelled"), INCLUDE_CANCELLED="true")
    assert repository.run(env) == ("created", 1), "the cancelled job is reported"


def test_the_issue_names_the_failed_jobs_and_the_run(repository: Repository) -> None:
    """A reader can reach the run from the issue and see which jobs failed.

    Parameters
    ----------
    repository : Repository
        Receives the issue.
    """
    repository.run(_env(9, NEEDS=_needs(kani="failure", loom="success")))
    issue = repository.issues[0]
    link = "https://github.com/o/r/actions/runs/9/attempts/1"
    assert issue["title"] == "Scheduled run failed: mutation-testing", "default title"
    assert link in issue["body"], "the issue links the run"
    assert "`kani`" in issue["body"], "the failed job is named"
    assert "`loom`" not in issue["body"], "a passing job is not"


@pytest.mark.parametrize(
    ("fields", "adopted"),
    [
        ({"user": {"login": "someone"}, "author_association": "NONE"}, False),
        ({"user": {"login": "someone"}, "author_association": "CONTRIBUTOR"}, False),
        ({"user": {"login": "someone"}, "author_association": "OWNER"}, True),
        ({"user": {"login": "someone"}, "author_association": "MEMBER"}, True),
        ({"user": {"login": "someone"}, "author_association": "COLLABORATOR"}, True),
        ({"state": "closed"}, False),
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
    assert repository.run(_env(1)) == expected, "only a trusted issue is adopted"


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
    assert repository.issues == [], "a refused lane writes nothing"


@pytest.mark.parametrize(
    "needs",
    [
        "",
        "{}",
        "[]",
        "null",
        '{"a": 1}',
        '{"a": {}}',
        '{"a": {"result": []}}',
        '{"a": {"result": {}}}',
        '{"a": {"result": null}}',
    ],
)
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
    marker = mod.lane_marker("mutation-testing")
    assert marker in sent["body"], "the new issue carries its lane marker"
    published = (tmp_path / "out").read_text(encoding="utf-8").splitlines()
    assert published == ["action=created", "issue_number=12"], "both outputs are set"


@posix_only
def test_the_script_reads_every_page_of_issues(tmp_path: Path) -> None:
    """A lane's issue is found on the second page, and a closed one is passed over.

    Parameters
    ----------
    tmp_path : Path
        Holds the fake ``gh``, its replies and the output file.
    """
    issue = {
        "body": mod.lane_marker("mutation-testing"),
        "user": {"login": mod.BOT_LOGIN},
    }
    pages = [
        [{**issue, "number": 3, "state": "closed"}],
        [{**issue, "number": 8, "state": "open"}],
    ]
    (tmp_path / "pages").write_text(json.dumps(pages), encoding="utf-8")
    gh = (
        'case "$*" in\n'
        '*"--method POST"*) cat > "$SENT"; echo "{}" ;;\n'
        "*comments*) echo '[[]]' ;;\n"
        '*--paginate*) cat "$(dirname "$0")/pages" ;;\n'
        "esac"
    )
    result = _run_script(tmp_path, gh)
    assert result.returncode == 0, result.stderr
    published = (tmp_path / "out").read_text(encoding="utf-8").splitlines()
    assert published == ["action=commented", "issue_number=8"], "issue 8 is used"


@posix_only
def test_a_refused_request_fails_the_step(tmp_path: Path) -> None:
    """A missing permission is an error that repeats what GitHub said.

    Parameters
    ----------
    tmp_path : Path
        Holds the fake ``gh``.
    """
    result = _run_script(tmp_path, "echo 'HTTP 403: not accessible' >&2; exit 1")
    assert result.returncode == 1, "the step fails"
    assert "HTTP 403: not accessible" in result.stderr, "GitHub's reason is shown"
    assert not (tmp_path / "out").exists(), "no output claims a report was made"
