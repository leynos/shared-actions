#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = ["syspath-hack>=0.4.0,<0.5.0", "typer>=0.17,<0.18"]
# ///
"""Validate that project versions in pyproject.toml files match the release version."""

from __future__ import annotations

import typing as typ
from pathlib import Path

import typer
from syspath_hack import prepend_project_root

prepend_project_root(start=Path(__file__).resolve().parent)

from bool_utils import coerce_bool

VERSION_OPTION = typer.Option(..., envvar="RESOLVED_VERSION")
PATTERN_OPTION = typer.Option("**/pyproject.toml", envvar="INPUT_TOML_GLOB")
FAIL_ON_DYNAMIC_OPTION = typer.Option(
    "false",
    envvar="INPUT_FAIL_ON_DYNAMIC_VERSION",
)
FAIL_ON_EMPTY_OPTION = typer.Option(
    "false",
    envvar="INPUT_FAIL_ON_EMPTY",
)
SKIP_DIRECTORIES_OPTION = typer.Option(
    "",
    envvar="INPUT_SKIP_DIRECTORIES",
)

# Common transient directories created by tooling (virtualenvs, caches,
# pytest artefacts such as ``.pytest_cache``/``.cache`` and coverage reports
# under ``htmlcov``) that should be ignored when searching for
# ``pyproject.toml`` files to validate.
DEFAULT_SKIP_PARTS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "dist",
    "build",
    ".direnv",
    ".mypy_cache",
    ".pytest_cache",
    ".cache",
    "htmlcov",
}

SKIP_PARTS = frozenset(DEFAULT_SKIP_PARTS)


def _iter_files(
    pattern: str, *, skip_parts: typ.Collection[str] | None = None
) -> typ.Iterable[Path]:
    """Yield existing files matching ``pattern`` whose path parts avoid skips.

    A file is skipped when any path part, including its file name, is in
    ``skip_parts``.
    """
    root = Path()
    skip = set(SKIP_PARTS if skip_parts is None else skip_parts)
    for path in sorted(
        root.glob(pattern), key=lambda candidate: tuple(candidate.parts)
    ):
        if not path.is_file():
            continue
        parts = set(path.parts)
        if parts & skip:
            continue
        yield path


def _parse_skip_directories(raw: str | None) -> set[str]:
    """Split a comma- or newline-separated list of directory names into a set."""
    if not raw:
        return set()
    normalized = raw.replace(",", "\n")
    return {part.strip() for part in normalized.splitlines() if part.strip()}


def _parse_bool(value: str | None) -> bool:
    """Return True when ``value`` is one of the recognised truthy strings."""
    if value is not None and value.strip().lower() == "y":
        return True
    try:
        return coerce_bool(value, default=False)
    except ValueError:
        # Preserve the release action's documented opt-in policy.
        return False


def _load_toml(path: Path) -> dict[str, object]:
    """Parse ``path`` as TOML.

    Raise ``RuntimeError`` on an ``OSError`` or a TOML parse failure. Invalid
    UTF-8 raises ``UnicodeDecodeError`` instead.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        message = f"{path}: failed to read: {exc}"
        raise RuntimeError(message) from exc

    try:
        import tomllib
    except ModuleNotFoundError as exc:  # pragma: no cover - python < 3.11
        message = "tomllib module is unavailable"
        raise RuntimeError(message) from exc

    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:  # type: ignore[attr-defined]
        message = f"{path}: failed to parse: {exc}"
        raise RuntimeError(message) from exc


def main(
    version: str = VERSION_OPTION,
    pattern: str = PATTERN_OPTION,
    fail_on_dynamic: str = FAIL_ON_DYNAMIC_OPTION,
    fail_on_empty: str = FAIL_ON_EMPTY_OPTION,
    skip_directories: str = SKIP_DIRECTORIES_OPTION,
) -> None:
    """Confirm that project versions in TOML files match the release version.

    Parameters
    ----------
    version : str
        Semantic version resolved for the release tag.
    pattern : str
        Glob pattern used to discover ``pyproject.toml`` files to inspect.
    fail_on_dynamic : str
        String flag that controls whether dynamic versions should raise an
        error.
    fail_on_empty : str
        String flag that controls whether missing matches should raise an
        error instead of logging a warning.
    skip_directories : str
        Comma- or newline-separated list of directory name components to ignore
        when matching ``pyproject.toml`` files.

    Raises
    ------
    typer.Exit
        Raised when TOML files cannot be read or contain mismatched versions.
    """
    skip_parts = set(SKIP_PARTS) | _parse_skip_directories(skip_directories)
    files = list(_iter_files(pattern, skip_parts=skip_parts))
    if not files:
        if _parse_bool(fail_on_empty):
            typer.echo(
                f"::error::No TOML files matched pattern {pattern}",
                err=True,
            )
            raise typer.Exit(1)
        typer.echo(f"::warning::No TOML files matched pattern {pattern}")
        return

    literal_version_errors: list[str] = []
    dynamic_errors: list[str] = []
    checked = 0
    fail_dynamic = _parse_bool(fail_on_dynamic)

    for path in files:
        try:
            data = _load_toml(path)
        except RuntimeError as exc:
            typer.echo(f"::error::{exc}", err=True)
            raise typer.Exit(1) from exc

        project = data.get("project")
        if not isinstance(project, dict):
            continue
        checked += 1

        dynamic = project.get("dynamic")
        dynamic_set = (
            {str(item) for item in dynamic}
            if isinstance(dynamic, list | tuple)
            else set()
        )
        if "version" in dynamic_set:
            message = f"{path}: uses dynamic 'version' (PEP 621)."
            if fail_dynamic:
                dynamic_errors.append(
                    f"{message} Set fail-on-dynamic-version=false to allow."
                )
            else:
                typer.echo(f"::notice::{message} Skipping version check.")
            continue

        toml_version = project.get("version")
        if toml_version is None:
            literal_version_errors.append(
                f"{path}: missing [project].version and not marked dynamic"
            )
            continue

        if str(toml_version) != version:
            literal_version_errors.append(
                f"{path}: [project].version '{toml_version}' != tag version '{version}'"
            )

    if dynamic_errors or literal_version_errors:
        for error in (*dynamic_errors, *literal_version_errors):
            typer.echo(f"::error::{error}", err=True)
        raise typer.Exit(1)

    typer.echo(
        f"Checked {checked} PEP 621 project file(s); all versions match {version}."
    )


if __name__ == "__main__":
    typer.run(main)
