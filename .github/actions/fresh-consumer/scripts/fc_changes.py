"""Decide whether a pull request changed anything a fresh consumer could see.

Callers put no `if:` on the action, so it filters changes itself. It skips only
when it can list what changed and none of it reaches a library's package or the
way the check runs. Whatever it cannot determine means a full check.
"""

from __future__ import annotations

import json
import os
import typing as typ
from pathlib import Path

from fc_archives import release_set, workspace_packages
from fc_model import FreshConsumerError
from fc_toolchain import run

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from fc_toolchain import Cargo

#: Files that change what Cargo does wherever they sit.
_ALWAYS = frozenset({"Cargo.toml", "rust-toolchain", "rust-toolchain.toml"})
#: A lockfile never reaches a consumer.
_NEVER = frozenset({"Cargo.lock"})


def pull_request_base(environment: cabc.Mapping[str, str]) -> str | None:
    """Return the base commit of the pull request being built.

    Parameters
    ----------
    environment:
        The job's environment.

    Returns
    -------
    str | None
        ``None`` outside a pull request, where nothing is ever skipped, and
        an empty string when the event does not name its base.
    """
    if environment.get("GITHUB_EVENT_NAME") != "pull_request":
        return None
    try:
        payload = Path(environment["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")
        base = json.loads(payload)["pull_request"]["base"]["sha"]
    except (KeyError, OSError, TypeError, ValueError):
        return ""
    return base if isinstance(base, str) and base.isalnum() else ""


def _git(directory: Path, *arguments: str) -> str | None:
    """Return what one Git command prints, or ``None`` when it fails."""
    environment = dict(os.environ) | {"GIT_TERMINAL_PROMPT": "0"}
    result = run(["git", *arguments], directory, environment)
    return result.stdout if result.returncode == 0 else None


def _changes(repository: Path, base: str) -> list[tuple[str, str]] | None:
    """Return each changed path with its status, or ``None`` when unknown."""
    if _git(repository, "cat-file", "-e", f"{base}^{{commit}}") is None:
        _git(repository, "fetch", "--quiet", "--no-tags", "--depth=1", "origin", base)
    output = _git(repository, "diff", "--name-status", "--no-renames", "-z", base, "--")
    if output is None:
        return None
    fields = output.split("\0")[:-1]
    return list(zip(fields[::2], fields[1::2], strict=True))


def _packaged(cargo: Cargo, manifest: Path, work: Path) -> set[Path]:
    """Return every file that a release of the workspace's libraries reads."""
    members = workspace_packages(cargo, manifest, work)
    names = set(release_set(members))
    files: set[Path] = set()
    for package in members:
        if package["name"] not in names:
            continue
        root = Path(package["manifest_path"]).parent
        listed = cargo.require(
            work,
            "package",
            "--list",
            "--allow-dirty",
            "--manifest-path",
            package["manifest_path"],
        ).splitlines()
        outside = [package.get("readme"), package.get("license_file")]
        files.update(
            (root / name).resolve() for name in [*listed, *filter(None, outside)]
        )
    return files


def _reaches(status: str, path: str, repository: Path, packaged: set[Path]) -> bool:
    """Return whether one change could alter the result of the check."""
    changed = Path(path)
    if changed.name in _NEVER:
        return False
    return (
        # A deleted file is in no package list, so it cannot be ruled out.
        status == "D"
        or changed.name in _ALWAYS
        or ".cargo" in changed.parts
        or changed.parts[:2] in {(".github", "workflows"), (".github", "actions")}
        # A submodule is listed by its directory, not by its files.
        or (repository / changed).is_dir()
        or (repository / changed).resolve() in packaged
    )


def reason_to_skip(cargo: Cargo, manifest: Path, work: Path, base: str) -> str | None:
    """Return why the check may be skipped, or ``None`` when it must run.

    Parameters
    ----------
    cargo:
        The Cargo that lists what each library packages.
    manifest:
        The workspace manifest.
    work:
        A scratch directory outside the checkout.
    base:
        The pull request's base commit; empty when unknown.
    """
    if not base:
        return None
    top = _git(manifest.parent, "rev-parse", "--show-toplevel")
    if top is None:
        return None
    repository = Path(top.strip()).resolve()
    changes = _changes(repository, base)
    if changes is None:
        return None
    try:
        packaged = _packaged(cargo, manifest, work)
    except FreshConsumerError:
        return None
    if any(_reaches(s, p, repository, packaged) for s, p in changes):
        return None
    return (
        f"none of the {len(changes)} changed files is a manifest, toolchain or "
        "Cargo setting, workflow, or part of a library's package"
    )
