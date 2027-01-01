"""Seed mutmut's sandbox with every file git tracks.

mutmut copies only ``source_paths``, ``also_copy`` and a short list of root
files into ``mutants/``, so a test that reads any other tracked file fails the
unmutated baseline. mutmut leaves a file that is already there alone, so
copying the tracked tree first gives the baseline the checkout's files.

The modification time must be preserved: mutmut reads a sandbox copy that is
newer than its source as already mutated, and would generate nothing for it.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import typing as typ

from plumbum import local
from plumbum.commands.processes import ProcessExecutionError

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

    Raises
    ------
    ProcessExecutionError
        If git fails for any other reason, so that a sandbox is never left
        unseeded in silence.

    """
    git = local["git"]["-C", str(root)]
    # The C locale, so the one expected failure can be told by its message.
    probe = git["rev-parse", "--is-inside-work-tree"].with_env(LC_ALL="C")
    status, stdout, stderr = probe.run(retcode=None)
    if status != 0:
        if "not a git repository" in stderr:
            return []
        raise ProcessExecutionError(probe.formulate(), status, stdout, stderr)
    listing = git["ls-files", "-z", "--recurse-submodules"]()
    return [name for name in listing.split("\0") if name]


def _keeps_link(root: Path, source: Path) -> bool:
    """Return whether the link at *source* is safe to recreate in the sandbox.

    mutmut writes mutated sources through whatever is at the sandbox path, so a
    link is recreated only when it stays inside the sandbox: relative, with a
    target inside *root* that is reached without leaving it (a route out and
    back in would dangle from the sandbox). A linked Python file is copied by
    content, as mutmut itself would copy it.
    """
    if source.suffix == ".py" or source.readlink().is_absolute():
        return False
    route = os.path.normpath(source.parent.relative_to(root) / source.readlink())
    if pathlib.Path(route).parts[:1] == ("..",):
        return False
    return source.resolve().is_relative_to(root.resolve())


def _copy_entry(root: Path, source: Path, target: Path) -> None:
    """Write *source* at *target*, as a link only where that is safe."""
    if source.is_symlink() and _keeps_link(root, source):
        shutil.copy2(source, target, follow_symlinks=False)
    elif source.is_dir():
        # A link to a directory outside the tree is copied by content.
        shutil.copytree(source, target)
    else:
        shutil.copy2(source, target)


def _has_nothing_to_copy(source: Path) -> bool:
    """Say whether *source* is missing, or a submodule that is not checked out."""
    if not source.exists():
        return True
    return source.is_dir() and not source.is_symlink()


def _seed_entry(root: Path, source: Path, target: Path) -> bool:
    """Copy one tracked entry, saying whether anything was written."""
    if target.is_symlink() or target.exists():
        return False
    if _has_nothing_to_copy(source):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    _copy_entry(root, source, target)
    return True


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
    # Joined to the root, so a relative and an absolute setting compare alike.
    sandbox = root / mutants_dir
    for name in tracked_files(root):
        if (root / name).is_relative_to(sandbox):
            continue
        written += _seed_entry(root, root / name, destination / name)
    return written
