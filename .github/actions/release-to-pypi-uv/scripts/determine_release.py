#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["syspath-hack>=0.4.0,<0.5.0", "typer>=0.17,<0.18"]
# ///
"""Resolve the release tag and semantic version for the current run."""

from __future__ import annotations

import os
import re
from pathlib import Path

import typer
from syspath_hack import prepend_project_root

prepend_project_root(start=Path(__file__).resolve().parent)

from actions_common import file_record
from workflow_scripts.github_commands import escape_data

TAG_OPTION = typer.Option(None, envvar="INPUT_TAG")
GITHUB_OUTPUT_OPTION = typer.Option(..., envvar="GITHUB_OUTPUT")


def _emit_outputs(dest: Path, tag: str, version: str) -> None:
    """Append the tag and version to ``dest`` as multiline GitHub outputs."""
    with dest.open("a", encoding="utf-8") as fh:
        for key, value in (("tag", tag), ("version", version)):
            fh.write(file_record(key, value, delimiter="__EOF__"))


def main(
    tag: str | None = TAG_OPTION, github_output: Path = GITHUB_OUTPUT_OPTION
) -> None:
    """Resolve the release tag for the workflow execution.

    Parameters
    ----------
    tag : str or None
        Optional release tag supplied via the action input or CLI argument.
    github_output : Path
        Destination file used to communicate outputs to GitHub Actions.

    Raises
    ------
    typer.Exit
        If a tag cannot be resolved or does not follow the ``vMAJOR.MINOR.PATCH``
        semantic versioning format.
    """
    ref_type = os.getenv("GITHUB_REF_TYPE", "")
    ref_name = os.getenv("GITHUB_REF_NAME", "")

    resolved_tag: str | None = None
    candidate_tag = (tag or "").strip()
    ref_name = ref_name.strip()
    if candidate_tag:
        resolved_tag = candidate_tag
    elif ref_type == "tag" and ref_name:
        resolved_tag = ref_name

    if not resolved_tag:
        typer.echo(
            "::error::No tag was provided and this run is not on a tag ref.",
            err=True,
        )
        raise typer.Exit(1)

    semver_pattern = r"v\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
    if not re.fullmatch(semver_pattern, resolved_tag):
        typer.echo(
            "::error::Tag must be a valid semantic version (e.g. v1.2.3), "
            f"got '{escape_data(resolved_tag)}'.",
            err=True,
        )
        raise typer.Exit(1)

    version = resolved_tag.removeprefix("v")

    _emit_outputs(github_output, resolved_tag, version)
    typer.echo(f"Resolved release tag: {resolved_tag} (version: {version})")


if __name__ == "__main__":
    typer.run(main)
