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

LANE_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

#: Who may own a tracking issue. Anyone can open an issue on a public
#: repository, so a marker in a stranger's issue must not capture the reports.
BOT_LOGIN = "github-actions[bot]"
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

Json = typ.Any
Api = typ.Callable[[str, "dict[str, str] | None"], Json]


class ReportError(RuntimeError):
    """The inputs are unusable or GitHub refused a request."""


@dc.dataclass(frozen=True)
class Outcome:
    """What the reporter did, and the issue it concerns."""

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

    Raises
    ------
    ReportError
        When the document is not a non-empty ``needs`` context.
    """
    failing = {"failure", "cancelled"} if include_cancelled else {"failure"}
    try:
        results = {job: entry["result"] for job, entry in json.loads(needs).items()}
    except (ValueError, AttributeError, KeyError, TypeError) as error:
        message = "needs must be the calling job's toJSON(needs)"
        raise ReportError(message) from error
    if not results:
        message = "needs is empty: list the jobs to report on under `needs:`"
        raise ReportError(message)
    return sorted(job for job, result in results.items() if result in failing)


def call_github(path: str, fields: dict[str, str] | None = None) -> Json:
    """Call the GitHub REST API through ``gh``.

    Parameters
    ----------
    path : str
        The endpoint, relative to the API root.
    fields : dict[str, str] or None
        A JSON body to POST; ``None`` reads every page of a list instead.

    Returns
    -------
    Any
        The created object, or the items of every page.

    Raises
    ------
    ReportError
        When ``gh`` fails or prints something other than JSON.
    """
    if fields is None:
        command, body = ["gh", "api", "--paginate", "--slurp", path], None
    else:
        command = ["gh", "api", "--method", "POST", path, "--input", "-"]
        body = json.dumps(fields)
    try:
        result = subprocess.run(  # noqa: S603,TID251 - fixed argv, no shell
            command,
            input=body,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        reply = json.loads(result.stdout)
    except subprocess.CalledProcessError as error:
        message = f"GitHub request to {path} failed: {error.stderr.strip()}"
        raise ReportError(message) from error
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        message = f"GitHub request to {path} failed: {error}"
        raise ReportError(message) from error
    if fields is None:
        return [item for page in reply for item in page]
    return reply


def find_open_issue(issues: list[Json], marker: str) -> Json | None:
    """Find the lane's open issue.

    Parameters
    ----------
    issues : list[Any]
        The repository's open issues, as the REST API lists them.
    marker : str
        The lane marker.

    Returns
    -------
    Any or None
        The oldest matching issue. Pull requests, and issues opened by people
        without write access, never match.
    """
    matches = [
        issue
        for issue in issues
        if "pull_request" not in issue
        and marker in (issue.get("body") or "")
        and (
            issue["user"]["login"] == BOT_LOGIN
            or issue.get("author_association") in TRUSTED_ASSOCIATIONS
        )
    ]
    return min(matches, key=lambda issue: issue["number"], default=None)


def describe_failure(env: typ.Mapping[str, str], jobs: list[str], now: str) -> str:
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


def report(
    env: typ.Mapping[str, str], api: Api = call_github, now: str | None = None
) -> Outcome:
    """Report the run described by the step environment.

    Parameters
    ----------
    env : Mapping[str, str]
        The variables ``action.yml`` sets.
    api : Callable
        Reads or writes GitHub; see :func:`call_github`.
    now : str or None
        The time to record; ``None`` uses the current time.

    Returns
    -------
    Outcome
        The action taken. Nothing is written unless a scheduled job failed.
    """
    marker = lane_marker(env["LANE"])
    jobs = failed_jobs(
        env["NEEDS"], include_cancelled=env.get("INCLUDE_CANCELLED") == "true"
    )
    if env["EVENT_NAME"] != "schedule":
        return Outcome("not-scheduled")
    if not jobs:
        return Outcome("no-failure")
    stamp = now or dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")
    evidence = describe_failure(env, jobs, stamp)
    attempt_marker = evidence.splitlines()[-1]
    issues = f"repos/{env['REPOSITORY']}/issues"
    issue = find_open_issue(api(f"{issues}?state=open&per_page=100", None), marker)
    if issue is None:
        body = (
            f"{evidence}\n\nWhile this issue is open, later failures are added as "
            "comments. Close it once the cause is fixed: the next failure then "
            f"opens a new issue.\n\n{marker}\n"
        )
        title = env.get("TITLE") or f"Scheduled run failed: {env['LANE']}"
        created = api(issues, {"title": title, "body": body})
        return Outcome("created", created["number"])
    number = issue["number"]
    comments = api(f"{issues}/{number}/comments?per_page=100", None)
    if any(attempt_marker in (post.get("body") or "") for post in [issue, *comments]):
        return Outcome("already-reported", number)
    api(f"{issues}/{number}/comments", {"body": evidence})
    return Outcome("commented", number)


def main() -> int:
    """Report the failure and publish the step outputs."""
    try:
        outcome = report(os.environ)
    except ReportError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    number = "" if outcome.issue_number is None else str(outcome.issue_number)
    lines = [f"action={outcome.action}", f"issue_number={number}"]
    print(" ".join(lines))
    if output_path := os.environ.get("GITHUB_OUTPUT"):
        with Path(output_path).open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
