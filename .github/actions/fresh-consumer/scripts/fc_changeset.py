"""Find out what a pull request changed and what the libraries package."""

from __future__ import annotations

import typing as typ
from pathlib import Path, PurePosixPath

import fc_changes
from fc_archives import release_set
from fc_changes import Change
from fc_metadata import workspace_packages
from fc_model import FreshConsumerError

if typ.TYPE_CHECKING:
    from fc_changes import Decision
    from fc_records import Package
    from fc_toolchain import Cargo, Git


def _change(repository: Path, lockfile: Path, status: str, name: str) -> Change:
    """Describe one changed path."""
    path = repository / name
    return Change(
        status,
        PurePosixPath(name),
        # Packaged files are listed by where they lead, so compare that.
        path.resolve(),
        is_directory=path.is_dir(),
        # The entry itself: a packaged file turned into a link to the lockfile
        # is not the lockfile.
        is_lockfile=path == lockfile,
    )


def fetch_base(git: Git, directory: Path, base: str) -> None:
    """Fetch the pull request's base commit if the checkout lacks it.

    A fetch that fails is left for `list_changes` to find.

    Parameters
    ----------
    git:
        The Git to ask.
    directory:
        A directory of the checkout.
    base:
        The base commit.
    """
    if git(directory, "cat-file", "-e", f"{base}^{{commit}}") is None:
        git(directory, "fetch", "--quiet", "--no-tags", "--depth=1", "origin", base)


def list_changes(git: Git, directory: Path, base: str) -> list[Change] | None:
    """List what differs from the pull request's base.

    Parameters
    ----------
    git:
        The Git to ask.
    directory:
        The workspace's directory; the `Cargo.lock` there is its lockfile.
    base:
        The base commit, which the checkout must already hold.

    Returns
    -------
    list[Change] | None
        The changes, or ``None`` when Git cannot say.
    """
    try:
        return _read_changes(git, directory, base)
    except (OSError, RuntimeError):
        # A path that cannot be inspected, such as a link loop, is unknown.
        return None


def _read_changes(git: Git, directory: Path, base: str) -> list[Change] | None:
    """Ask Git for the changes and describe each path."""
    top = git(directory, "rev-parse", "--show-toplevel")
    if top is None:
        return None
    repository = Path(top.strip()).resolve()
    output = git(repository, "diff", "--name-status", "--no-renames", "-z", base, "--")
    if output is None:
        return None
    fields = output.split("\0")[:-1]
    lockfile = directory.resolve() / "Cargo.lock"
    return [
        _change(repository, lockfile, status, name)
        for status, name in zip(fields[::2], fields[1::2], strict=True)
    ]


def _files(cargo: Cargo, package: Package, work: Path) -> set[Path]:
    """Return the files one package's release reads."""
    listed = cargo.require(
        work,
        "package",
        "--list",
        "--allow-dirty",
        "--manifest-path",
        str(package.manifest),
    ).splitlines()
    root = typ.cast("Path", package.manifest).parent
    return {(root / name).resolve() for name in [*listed, *package.outside]}


def packaged_files(cargo: Cargo, manifest: Path, work: Path) -> set[Path] | None:
    """List every file that a release of the workspace's libraries reads.

    Parameters
    ----------
    cargo:
        The Cargo that lists package contents.
    manifest:
        The workspace manifest.
    work:
        A scratch directory outside the checkout.

    Returns
    -------
    set[Path] | None
        The files, or ``None`` when Cargo cannot list them.
    """
    try:
        members = workspace_packages(cargo, manifest, work)
        names = set(release_set(members))
        return set().union(
            *(_files(cargo, p, work) for p in members if p.name in names)
        )
    except (FreshConsumerError, OSError, RuntimeError):
        return None


def pull_request_decision(
    cargo: Cargo, git: Git, manifest: Path, base: str
) -> Decision:
    """Decide whether a pull request needs the check.

    Parameters
    ----------
    cargo:
        The Cargo that lists package contents; its home is the scratch area.
    git:
        The Git to ask.
    manifest:
        The workspace manifest.
    base:
        The base commit; empty when unknown.

    Returns
    -------
    Decision
        The decision.
    """
    changes = list_changes(git, manifest.parent, base) if base else None
    if changes is None:
        return fc_changes.decide(None, None)
    packaged = packaged_files(cargo, manifest, cargo.cargo_home)
    return fc_changes.decide(changes, packaged)
