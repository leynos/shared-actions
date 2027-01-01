"""Judge a change-scoped run that found no mutant to test.

A scoped run can be empty for two reasons. The changed files may hold nothing
cargo-mutants can mutate, which is expected. Or the caller's filters may never
reach the package they belong to, as when a workspace with a root package is
mutated without ``--workspace``; left green, that stays unnoticed for ever.
The difference is whether the whole tree, under the same filters, lists a
mutant in each changed file's package.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import json
import tomllib
import typing as typ
from pathlib import PurePosixPath

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from .mutation_cargo_invocation import MutantsInvocation


def whole_tree(invocation: MutantsInvocation) -> MutantsInvocation:
    """Return *invocation* without its change scope or shard."""
    return dataclasses.replace(invocation, files=(), shard=0, shard_count=1)


def listing_arguments(arguments: cabc.Sequence[str]) -> list[str]:
    """Turn whole-tree run arguments into an inventory listing."""
    return [*(a for a in arguments if a != "--in-place"), "--list", "--json"]


def _package_of(root: Path, name: str) -> str | None:
    """Return the name of the package that holds *name*, if any."""
    directory = (root / name).parent
    while directory.is_relative_to(root):
        manifest = directory / "Cargo.toml"
        if manifest.is_file():
            package = tomllib.loads(manifest.read_text(encoding="utf-8")).get("package")
            if package is not None:
                return package.get("name")
        directory = directory.parent
    return None


def _is_excluded(name: str, glob: str) -> bool:
    """Match *glob* as cargo-mutants matches ``--exclude``.

    A glob without a slash names a file or directory at any depth. One with a
    slash matches the whole path, where ``*`` stays within one component and
    ``**`` spans any number.
    """
    path = PurePosixPath(name)
    if "/" not in glob:
        return any(fnmatch.fnmatchcase(part, glob) for part in path.parts)
    return path.full_match(glob)


def unreached_files(
    root: Path, invocation: MutantsInvocation, listing: str
) -> list[str]:
    """Return the changed files whose package the filters never reach.

    Parameters
    ----------
    root : Path
        The directory the changed files are relative to.
    invocation : MutantsInvocation
        The scoped run that found nothing.
    listing : str
        ``cargo mutants --list --json`` output for the whole tree.

    Returns
    -------
    list[str]
        Changed files, not deliberately excluded, whose package lists no
        mutant anywhere. Empty means the run had nothing to mutate.

    Raises
    ------
    ValueError
        If *listing* or a manifest cannot be read as expected.

    """
    mutants = json.loads(listing)
    if not isinstance(mutants, list):
        message = "the mutant listing must be a JSON list"
        raise ValueError(message)  # noqa: TRY004 - a bad document, not a bad type
    reached = {entry.get("package") for entry in mutants}
    return [
        name
        for name in invocation.files
        if not any(_is_excluded(name, glob) for glob in invocation.exclude_globs)
        and _package_of(root, name) not in reached
    ]
