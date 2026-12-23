#!/usr/bin/env python3
"""Report a failed scheduled run on one open issue per lane.

The first failure opens an issue. A later failure comments on it while it stays
open. Only open issues are searched, so a failure after the issue is closed
opens a new one. A hidden marker in the issue body, not the title, identifies
the lane.

Examples
--------
>>> lane_marker("mutation-testing")
'<!-- scheduled-failure lane=mutation-testing -->'
>>> failed_jobs('{"a": {"result": "failure"}, "b": {"result": "success"}}')
['a']
"""

from __future__ import annotations

import dataclasses as dc
import datetime as dt
import json
import os
import re
import subprocess
import sys
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

LANE_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

#: Whose issues and comments may carry a marker. Anyone can post on a public
#: repository, so a stranger's marker must neither capture nor suppress a report.
BOT_LOGIN = "github-actions[bot]"
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

NEW_ISSUE_NOTE = (
    "While this issue is open, later failures are added as comments. Close it "
    "once the cause is fixed: the next failure then opens a new issue."
)

Json = typ.Any


class ReportError(RuntimeError):
    """The inputs are unusable or GitHub refused a request.

    Raised for a mistake in the calling job, and when ``gh`` fails. Its message
    is written for the person reading the run, and :func:`main` prints it as a
    workflow error.
    """


@dc.dataclass(frozen=True)
class IssueStore:
    """Where issues and their comments are read and written.

    Attributes
    ----------
    read : Callable[[str], list[Any]]
        Returns every item of the list at a REST path.
    create : Callable[[str, dict[str, str]], Any]
        Creates an item under a REST path and returns it.
    """

    read: cabc.Callable[[str], list[Json]]
    create: cabc.Callable[[str, dict[str, str]], Json]


@dc.dataclass(frozen=True)
class Outcome:
    """What the reporter did, and the issue it concerns.

    Attributes
    ----------
    action : str
        ``created``, ``commented``, ``already-reported``, ``not-scheduled`` or
        ``no-failure``.
    issue_number : int or None
        The issue written to or matched; ``None`` when nothing was reported.
    """

    action: str
    issue_number: int | None = None


def lane_marker(lane: str) -> str:
    """Return the hidden comment that ties an issue to a lane.

    Parameters
    ----------
    lane : str
        The lane key.

    Returns
    -------
    str
        An HTML comment.

    Raises
    ------
    ReportError
        When the key is not lowercase letters, digits and single hyphens.
    """
    if not LANE_PATTERN.fullmatch(lane):
        message = f"lane must be lowercase letters, digits and hyphens, got {lane!r}"
        raise ReportError(message)
    return f"<!-- scheduled-failure lane={lane} -->"


def job_result(entry: Json) -> str:
    """Return the result in one job's entry of the ``needs`` context.

    Parameters
    ----------
    entry : Any
        The decoded entry.

    Returns
    -------
    str
        A result such as ``success`` or ``failure``.

    Raises
    ------
    ReportError
        When the entry holds no result, or one that is not a string.
    """
    result = entry.get("result") if isinstance(entry, dict) else None
    if not isinstance(result, str):
        message = "needs must give each job a result, as the job's toJSON(needs) does"
        raise ReportError(message)
    return result


def job_results(needs: str) -> dict[str, str]:
    """Read each job's result from a ``toJSON(needs)`` document.

    Parameters
    ----------
    needs : str
        The calling job's ``needs`` context as JSON.

    Returns
    -------
    dict[str, str]
        The results, by job.

    Raises
    ------
    ReportError
        When the document is not a non-empty ``needs`` context.
    """
    try:
        jobs = json.loads(needs)
    except ValueError as error:
        message = "needs is not JSON: pass the calling job's toJSON(needs)"
        raise ReportError(message) from error
    if not jobs or not isinstance(jobs, dict):
        message = "needs names no jobs: list the jobs to report on under `needs:`"
        raise ReportError(message)
    return {job: job_result(entry) for job, entry in jobs.items()}


def failed_jobs(needs: str, *, include_cancelled: bool = False) -> list[str]:
    """Name the jobs that failed in a ``toJSON(needs)`` document.

    Parameters
    ----------
    needs : str
        The calling job's ``needs`` context as JSON.
    include_cancelled : bool
        Whether a cancelled job counts as failed.

    Returns
    -------
    list[str]
        The failed jobs, sorted.
    """
    failing = {"failure", "cancelled"} if include_cancelled else {"failure"}
    return sorted(
        job for job, result in job_results(needs).items() if result in failing
    )


def run_gh(path: str, *options: str, body: str | None = None) -> Json:
    """Call one GitHub REST endpoint through ``gh api``.

    Parameters
    ----------
    path : str
        The endpoint, relative to the API root.
    *options : str
        Further ``gh api`` options.
    body : str or None
        The request body, for a call that reads it from standard input.

    Returns
    -------
    Any
        The decoded JSON reply.

    Raises
    ------
    ReportError
        When ``gh`` fails or prints something other than JSON.
    """
    command = ["gh", "api", path, *options]
    try:
        result = subprocess.run(  # noqa: S603,TID251 - fixed argv, no shell
            command,
            input=body,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        detail = getattr(error, "stderr", None) or error
        message = f"GitHub request to {path} failed: {detail}".strip()
        raise ReportError(message) from error


def read_items(path: str) -> list[Json]:
    """Return every item of the list at a REST path, from all its pages.

    Parameters
    ----------
    path : str
        The endpoint, relative to the API root.

    Returns
    -------
    list[Any]
        The open issues, or an issue's comments.
    """
    pages = run_gh(f"{path}?state=open&per_page=100", "--paginate", "--slurp")
    return [item for page in pages for item in page]


def create_item(path: str, fields: dict[str, str]) -> Json:
    """Create an item under a REST path and return it.

    Parameters
    ----------
    path : str
        The endpoint, relative to the API root.
    fields : dict[str, str]
        The new item's fields.

    Returns
    -------
    Any
        The item GitHub created.
    """
    body = json.dumps(fields)
    return run_gh(path, "--method", "POST", "--input", "-", body=body)


def is_trusted(post: Json) -> bool:
    """Return whether an issue or comment may carry a marker the action obeys.

    Parameters
    ----------
    post : Any
        An issue or comment.

    Returns
    -------
    bool
        ``True`` when GitHub Actions, or an owner, member or collaborator of
        the repository, wrote it.
    """
    return (
        post["user"]["login"] == BOT_LOGIN
        or post.get("author_association") in TRUSTED_ASSOCIATIONS
    )


def has_marker(post: Json, marker: str) -> bool:
    """Return whether a trusted issue or comment contains a marker.

    Parameters
    ----------
    post : Any
        An issue or comment; its body can be null.
    marker : str
        The marker to look for.

    Returns
    -------
    bool
        ``True`` when the body contains it and :func:`is_trusted` accepts the
        author.
    """
    return marker in (post.get("body") or "") and is_trusted(post)


def find_open_issue(issues: list[Json], marker: str) -> Json | None:
    """Find the lane's open issue.

    Parameters
    ----------
    issues : list[Any]
        The repository's issues, as the REST API lists them.
    marker : str
        The lane marker.

    Returns
    -------
    Any or None
        The oldest matching issue. Closed issues, pull requests, and issues
        that :func:`is_trusted` rejects, never match.
    """
    matches = [
        issue
        for issue in issues
        if issue["state"] == "open"
        and "pull_request" not in issue
        and has_marker(issue, marker)
    ]
    return min(matches, key=lambda issue: issue["number"], default=None)


def describe_failure(env: cabc.Mapping[str, str], jobs: list[str], now: str) -> str:
    """Write the evidence for one failed run.

    Parameters
    ----------
    env : Mapping[str, str]
        The step environment.
    jobs : list[str]
        The jobs that failed.
    now : str
        The time to record.

    Returns
    -------
    str
        Markdown that ends with a marker for the run attempt.
    """
    run_id, attempt = env["RUN_ID"], env["RUN_ATTEMPT"]
    url = f"{env['SERVER_URL']}/{env['REPOSITORY']}/actions/runs/{run_id}"
    names = ", ".join(f"`{job}`" for job in jobs)
    return "\n".join(
        [
            f"The scheduled run of **{env['WORKFLOW']}** failed.",
            "",
            f"- Run: {url}/attempts/{attempt}",
            f"- Failed jobs: {names}",
            f"- Commit: {env['SHA']}",
            f"- Reported: {now}",
            "",
            f"<!-- scheduled-failure run={run_id} attempt={attempt} -->",
        ]
    )


def record_failure(
    env: cabc.Mapping[str, str], evidence: str, store: IssueStore
) -> Outcome:
    """Add the evidence to the lane's open issue, or open one.

    Parameters
    ----------
    env : Mapping[str, str]
        Reads ``REPOSITORY``, ``LANE`` and ``TITLE``.
    evidence : str
        The text from :func:`describe_failure`.
    store : IssueStore
        Where the issues are.

    Returns
    -------
    Outcome
        ``created``, ``commented`` or ``already-reported``.
    """
    marker = lane_marker(env["LANE"])
    issues = f"repos/{env['REPOSITORY']}/issues"
    issue = find_open_issue(store.read(issues), marker)
    if issue is None:
        title = env.get("TITLE") or f"Scheduled run failed: {env['LANE']}"
        body = f"{evidence}\n\n{NEW_ISSUE_NOTE}\n\n{marker}\n"
        created = store.create(issues, {"title": title, "body": body})
        return Outcome("created", created["number"])
    comments = f"{issues}/{issue['number']}/comments"
    attempt_marker = evidence.splitlines()[-1]
    if any(has_marker(post, attempt_marker) for post in [issue, *store.read(comments)]):
        return Outcome("already-reported", issue["number"])
    store.create(comments, {"body": evidence})
    return Outcome("commented", issue["number"])


def report(env: cabc.Mapping[str, str], store: IssueStore, now: dt.datetime) -> Outcome:
    """Report the run described by the step environment.

    Parameters
    ----------
    env : Mapping[str, str]
        The variables ``action.yml`` sets.
    store : IssueStore
        Where the issues are.
    now : datetime
        The time to record, in UTC.

    Returns
    -------
    Outcome
        The action taken. Nothing is written unless a scheduled job failed.
    """
    lane_marker(env["LANE"])  # Refuse a bad key on every event, not only on failure.
    jobs = failed_jobs(
        env["NEEDS"], include_cancelled=env.get("INCLUDE_CANCELLED") == "true"
    )
    if env["EVENT_NAME"] != "schedule":
        return Outcome("not-scheduled")
    if not jobs:
        return Outcome("no-failure")
    evidence = describe_failure(env, jobs, f"{now:%Y-%m-%d %H:%M} UTC")
    return record_failure(env, evidence, store)


def write_outputs(outcome: Outcome, output_path: str | None) -> None:
    """Publish the outcome as step outputs and a one-line summary.

    Parameters
    ----------
    outcome : Outcome
        What the reporter did.
    output_path : str or None
        The ``GITHUB_OUTPUT`` file, or ``None`` to print only.
    """
    number = "" if outcome.issue_number is None else str(outcome.issue_number)
    lines = [f"action={outcome.action}", f"issue_number={number}"]
    print(" ".join(lines))
    if output_path:
        with Path(output_path).open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")


def main() -> int:
    """Report the failure and publish the step outputs.

    Returns
    -------
    int
        ``0`` when the run was reported or needed no report. ``1`` when a
        :class:`ReportError` stopped it; the message is printed as a workflow
        error and no output is written.
    """
    try:
        outcome = report(
            os.environ, IssueStore(read_items, create_item), dt.datetime.now(dt.UTC)
        )
    except ReportError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    write_outputs(outcome, os.environ.get("GITHUB_OUTPUT"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
