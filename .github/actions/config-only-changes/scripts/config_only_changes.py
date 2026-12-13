#!/usr/bin/env python3
"""Decide whether a pull request changes only config-only files.

A paid build job reads no file that is only configuration, so a pull request
that touches nothing else can skip it. The decision is conservative: any file
outside the list, any event but a pull request, and any failure to read the
file list all run the full pipeline.

Examples
--------
>>> classify(["CODEOWNERS", ".github/dependabot.yml"], DEFAULT_PATTERNS)
Decision(config_only=True, reason='all-config-only')
>>> classify([".github/dependabot.yml", "src/lib.rs"], DEFAULT_PATTERNS)
Decision(config_only=False, reason='has-other-changes')
"""

from __future__ import annotations

import dataclasses as dc
import os
import re
import subprocess
import sys
import typing as typ
from pathlib import Path

DEFAULT_PATTERNS: tuple[str, ...] = (
    ".github/dependabot.yml",
    ".github/dependabot.yaml",
    ".github/ISSUE_TEMPLATE/**",
    ".github/PULL_REQUEST_TEMPLATE*",
    ".github/PULL_REQUEST_TEMPLATE/**",
    "CODEOWNERS",
    ".github/CODEOWNERS",
    "docs/CODEOWNERS",
    ".github/FUNDING.yml",
    ".coderabbit.yaml",
)

#: The REST endpoint stops listing at this many files, so a list of exactly
#: this length may be truncated and cannot prove a pull request config-only.
FILE_LIST_LIMIT = 3000


@dc.dataclass(frozen=True)
class Decision:
    """The classifier's answer and the closed-set reason for it."""

    config_only: bool
    reason: str


class FileListUnavailableError(RuntimeError):
    """The pull request's changed files could not be read."""


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a path glob into an anchored regular expression.

    ``*`` and ``?`` stay inside one path segment; ``**`` crosses segments.

    Examples
    --------
    >>> bool(glob_to_regex("a/**").fullmatch("a/b/c.txt"))
    True
    >>> bool(glob_to_regex("a/*").fullmatch("a/b/c.txt"))
    False
    """
    out: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if pattern.startswith("**", index):
            out.append(".*")
            index += 2
            continue
        out.append({"*": "[^/]*", "?": "[^/]"}.get(char, re.escape(char)))
        index += 1
    return re.compile("".join(out))


def matches_any(path: str, patterns: typ.Iterable[str]) -> bool:
    """Return whether the path matches at least one glob."""
    return any(glob_to_regex(pattern).fullmatch(path) for pattern in patterns)


def classify(files: typ.Sequence[str], patterns: typ.Sequence[str]) -> Decision:
    """Classify a pull request's changed paths against the config-only list."""
    if not files:
        return Decision(config_only=False, reason="no-changed-files")
    if len(files) >= FILE_LIST_LIMIT:
        return Decision(config_only=False, reason="too-many-files")
    if all(matches_any(path, patterns) for path in files):
        return Decision(config_only=True, reason="all-config-only")
    return Decision(config_only=False, reason="has-other-changes")


def split_patterns(text: str) -> list[str]:
    """Split a newline-separated pattern input, dropping blanks and comments."""
    lines = (line.strip() for line in text.splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def resolve_patterns(configured: str, extra: str) -> list[str]:
    """Return the configured list, or the default, plus the extra patterns."""
    base = split_patterns(configured) or list(DEFAULT_PATTERNS)
    return [*base, *split_patterns(extra)]


def fetch_changed_files(repository: str, number: str) -> list[str]:
    """List the paths a pull request changes, including renamed-from paths."""
    command = [
        "gh",
        "api",
        "--paginate",
        f"repos/{repository}/pulls/{number}/files",
        "--jq",
        ".[] | .filename, (.previous_filename // empty)",
    ]
    try:
        result = subprocess.run(  # noqa: S603,TID251 - fixed argv, no shell
            command, capture_output=True, text=True, check=True, timeout=120
        )
    except (OSError, subprocess.SubprocessError) as error:
        message = f"could not list the pull request's files: {error}"
        raise FileListUnavailableError(message) from error
    return [line for line in result.stdout.splitlines() if line]


def decide(
    env: typ.Mapping[str, str],
    fetch: typ.Callable[[str, str], list[str]] = fetch_changed_files,
) -> Decision:
    """Compute the decision from the step environment."""
    if env.get("EVENT_NAME") != "pull_request":
        return Decision(config_only=False, reason="not-a-pull-request")
    patterns = resolve_patterns(
        env.get("CONFIG_ONLY_PATHS", ""), env.get("EXTRA_PATHS", "")
    )
    try:
        files = fetch(env.get("REPOSITORY", ""), env.get("PR_NUMBER", ""))
    except FileListUnavailableError as error:
        print(f"::warning::{error}; running the full pipeline", file=sys.stderr)
        return Decision(config_only=False, reason="file-list-unavailable")
    return classify(files, patterns)


def write_outputs(decision: Decision, output_path: str | None) -> None:
    """Publish the decision as step outputs and a one-line summary."""
    lines = [
        f"config_only={'true' if decision.config_only else 'false'}",
        f"reason={decision.reason}",
    ]
    print(" ".join(lines))
    if output_path:
        with Path(output_path).open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")


def main() -> int:
    """Entry point: classify and publish."""
    write_outputs(decide(os.environ), os.environ.get("GITHUB_OUTPUT"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
