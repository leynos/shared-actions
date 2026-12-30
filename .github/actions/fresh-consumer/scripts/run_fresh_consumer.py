#!/usr/bin/env python3
"""Run the fresh-consumer check from the composite action's environment."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import typing as typ
from pathlib import Path

import fc_check
import fc_summary
from fc_model import FreshConsumerError

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from workflow_scripts.github_commands import escape_data

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _append(variable: str, text: str) -> None:
    """Append *text* to the runner file that *variable* names, if it is set."""
    if target := os.environ.get(variable):
        with Path(target).open("a", encoding="utf-8") as handle:
            handle.write(text)


def pull_request_base(environment: cabc.Mapping[str, str]) -> str | None:
    """Return the base commit of the pull request being built.

    Parameters
    ----------
    environment:
        The job's environment.

    Returns
    -------
    str | None
        ``None`` outside a pull request, where nothing is ever skipped, and an
        empty string when the event does not name a base commit.
    """
    if environment.get("GITHUB_EVENT_NAME") != "pull_request":
        return None
    try:
        payload = Path(environment["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")
        base = json.loads(payload)["pull_request"]["base"]["sha"]
    except (KeyError, OSError, TypeError, ValueError):
        return ""
    return base if isinstance(base, str) and base.isalnum() else ""


def request_from_environment() -> fc_check.Request:
    """Read the action's inputs, which only locate what is checked.

    Returns
    -------
    fc_check.Request
        Built from the ``INPUT_*`` variables and the pull request event.
    """
    directory = os.environ.get("INPUT_CANDIDATE_DIRECTORY", "").strip()
    return fc_check.Request(
        source=os.environ.get("INPUT_SOURCE", "workspace").strip(),
        manifest=Path(os.environ.get("INPUT_MANIFEST_PATH", "Cargo.toml")).resolve(),
        candidate_directory=Path(directory).resolve() if directory else None,
        packages=tuple(os.environ.get("INPUT_PACKAGES", "").split()),
        base=pull_request_base(os.environ),
    )


def scratch_parent(environment: cabc.Mapping[str, str]) -> str | None:
    """Choose where the generated consumers and their build output go.

    Parameters
    ----------
    environment:
        The job's environment.

    Returns
    -------
    str | None
        The runner's temporary directory, or ``None`` for the system one when
        there is none, or when Cargo configuration above it (a
        `~/.cargo/config.toml` on some runners) would reach the consumer.
    """
    runner = environment.get("RUNNER_TEMP", "")
    if not runner or not Path(runner).is_dir():
        return None
    reached = any(
        (parent / ".cargo" / name).exists()
        for parent in (Path(runner).resolve(), *Path(runner).resolve().parents)
        for name in ("config", "config.toml")
    )
    return None if reached else runner


def main() -> int:
    """Run the check and write its report, summary, outputs and warnings.

    Returns
    -------
    int
        0 when the verdict is ``pass``; 1 when it is ``fail`` or the source
        cannot be read.
    """
    report_path = Path(
        os.environ.get("INPUT_REPORT_PATH") or "fresh-consumer-report.json"
    ).resolve()
    try:
        # Outside the checkout, so no Cargo configuration above the consumer
        # reaches it.
        with tempfile.TemporaryDirectory(
            prefix="fresh-consumer-",
            dir=scratch_parent(os.environ),
            ignore_cleanup_errors=True,
        ) as work:
            report = fc_check.check(
                request_from_environment(), fc_check.Runtime(Path(work))
            )
    except FreshConsumerError as error:
        print(f"::error title=fresh-consumer::{escape_data(str(error))}")
        return 1
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    text = fc_summary.summary(report)
    print(text)
    _append("GITHUB_STEP_SUMMARY", text)
    _append(
        "GITHUB_OUTPUT",
        f"report-path={report_path}\nverdict={report['verdict']}\n",
    )
    for library in report["libraries"]:
        if library["verdict"] == "warning":
            message = f"{library['name']}: {library['message']}"
            print(f"::warning title=fresh-consumer::{escape_data(message)}")
    return 0 if report["verdict"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
