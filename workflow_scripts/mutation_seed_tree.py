"""Seed mutmut's sandbox with every file git tracks.

mutmut copies only ``source_paths``, ``also_copy`` and a short list of root
files into ``mutants/``, so a test that reads any other tracked file fails the
unmutated baseline. mutmut leaves a file that is already there alone, so
copying the tracked tree first gives the baseline the checkout's files.

The modification time must be preserved: mutmut reads a sandbox copy that is
newer than its source as already mutated, and would generate nothing for it.
"""

from __future__ import annotations

import shutil
import typing as typ

from plumbum import local

if typ.TYPE_CHECKING:
    from pathlib import Path


def tracked_files(root: Path) -> list[str]:
    """Return the files git tracks under *root*, submodule contents included.

    Parameters
    ----------
    root : Path
        The project directory; paths are returned relative to it.

    Returns
    -------
    list[str]
        The tracked paths, or an empty list when *root* is not in a git work
        tree. A submodule that is not checked out appears as its directory.

    """
    git = local["git"]["-C", str(root)]
    status, _, _ = git["rev-parse", "--is-inside-work-tree"].run(retcode=None)
    if status != 0:
        return []
    listing = git["ls-files", "-z", "--recurse-submodules"]()
    return [name for name in listing.split("\0") if name]


def _keeps_link(root: Path, source: Path) -> bool:
    """Return whether the link at *source* is safe to recreate in the sandbox.

    mutmut writes mutated sources through whatever is at the sandbox path, so a
    link is recreated only when it stays inside the sandbox: relative, with a
    target inside *root*. A linked Python file is copied by content, as mutmut
    itself would copy it.
    """
    if source.suffix == ".py" or source.readlink().is_absolute():
        return False
    return source.resolve().is_relative_to(root.resolve())


def seed_tree(root: Path, destination: Path, mutants_dir: str = "mutants") -> int:
    """Copy the tracked files of *root* into *destination*.

    Parameters
    ----------
    root : Path
        The project directory.
    destination : Path
        The sandbox to fill. A path already there is left alone.
    mutants_dir : str
        mutmut's sandbox directory, whose own contents are never copied.

    Returns
    -------
    int
        The number of files and links written.

    """
    written = 0
    for name in tracked_files(root):
        source = root / name
        target = destination / name
        if name.split("/", 1)[0] == mutants_dir:
            continue
        if target.is_symlink() or target.exists() or not source.is_file():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        follow = not (source.is_symlink() and _keeps_link(root, source))
        # A link that leaves the tree is copied by content: ``is_file`` above
        # has already established that it resolves to a file.
        shutil.copy2(source, target, follow_symlinks=follow)
        written += 1
    return written
