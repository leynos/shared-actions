"""Reject additional-file sources that the staging reset would delete.

The reset removes ``pkgroot``, ``build``, ``Resources`` and ``dist.xml``
beneath the action's ``.macos-package`` work directory. This module walks each
supplied source, its ancestors, its symlink hops and each hop's ancestors,
comparing staging entries by directory-entry identity rather than by resolved
target. A relative cycle terminates because link keys are normalized and the
walk is bounded.

An absent path is a non-match. Other filesystem errors become ``ActionError``
naming the path, so an unreadable source is never silently accepted.
"""

from __future__ import annotations

import errno
import os
import tempfile
import typing as typ
from pathlib import Path

from _utils import ActionError

__all__ = ["reject_staging_sources"]

_RESET_DIRECTORY_NAMES = ("pkgroot", "build", "Resources")
_MAX_LINK_HOPS = 64
_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR})
_UNRESOLVABLE_ERRNOS = frozenset({errno.ELOOP, errno.ENAMETOOLONG})


def reject_staging_sources(
    specs: typ.Sequence[tuple[str, str]],
    staging_root: Path,
) -> None:
    """Reject additional sources that the staging reset would delete.

    Parameters
    ----------
    specs : sequence of tuple[str, str]
        Source and destination text pairs; only the source is used.
    staging_root : pathlib.Path
        Resolved ``.macos-package`` work directory whose entries are reset.

    Raises
    ------
    ActionError
        When a source is inside a staging path or cannot be inspected.
    """
    reset_dirs = [staging_root / name for name in _RESET_DIRECTORY_NAMES]
    dist_xml = staging_root / "dist.xml"
    for source_text, _ in specs:
        supplied = _expanded_source(source_text)
        if _path_touches_reset(supplied, reset_dirs, dist_xml, scratch=staging_root):
            msg = (
                "Additional file source must be outside the action staging "
                f"paths: {source_text}"
            )
            raise ActionError(msg)


def _expanded_source(source_text: str) -> Path:
    """Return the absolute supplied source path, reporting expansion errors."""
    try:
        return Path(source_text).expanduser().absolute()
    except (OSError, RuntimeError) as exc:
        msg = f"Additional file source could not be expanded: {source_text}: {exc}"
        raise ActionError(msg) from exc


def _raise_inspection_error(path: Path, exc: OSError) -> typ.NoReturn:
    """Report a filesystem failure while guarding a source."""
    msg = f"Could not inspect additional file source path {path}: {exc}"
    raise ActionError(msg) from exc


def _lstat(path: Path) -> os.stat_result | None:
    """Return the entry's status without following it, or ``None`` if absent."""
    try:
        return path.lstat()
    except OSError as exc:
        if exc.errno in _ABSENT_ERRNOS:
            return None
        _raise_inspection_error(path, exc)


def _same_entry(first: Path, second: Path) -> bool:
    """Return whether two paths name the same entry, not following links."""
    first_stat = _lstat(first)
    second_stat = _lstat(second)
    if first_stat is None or second_stat is None:
        return False
    return os.path.samestat(first_stat, second_stat)


def _same_directory(first: Path, second: Path) -> bool:
    """Return whether two paths resolve to the same directory."""
    try:
        return first.samefile(second)
    except OSError as exc:
        if exc.errno in _ABSENT_ERRNOS:
            return False
        _raise_inspection_error(first, exc)


def _resolved(path: Path) -> Path | None:
    """Return ``path`` with symlinks resolved, or ``None`` if unresolvable.

    Link cycles and over-long chains have no single target; other filesystem
    errors are reported instead of being treated as a non-match.
    """
    try:
        return path.resolve()
    except RuntimeError:
        return None
    except OSError as exc:
        if exc.errno in _UNRESOLVABLE_ERRNOS:
            return None
        _raise_inspection_error(path, exc)


def _is_reset_path(
    candidate: Path, reset_dirs: typ.Sequence[Path], dist_xml: Path
) -> bool:
    """Return whether the staging reset removes ``candidate``."""
    if candidate == dist_xml:
        return True
    return any(
        candidate == directory or directory in candidate.parents
        for directory in reset_dirs
    )


def _link_key(path: Path) -> Path:
    """Return a normalized key for cycle detection along a link chain."""
    return Path(os.path.normpath(path))


def _symlink_targets(path: Path) -> typ.Iterator[Path]:
    """Yield each symlink target on the chain from ``path``.

    Link paths are tracked in normalized form and the walk is bounded, so a
    relative cycle that spells the same entry through ``..`` terminates.
    """
    current = path
    seen: set[Path] = set()
    while current.is_symlink():
        key = _link_key(current)
        if key in seen or len(seen) >= _MAX_LINK_HOPS:
            break
        seen.add(key)
        try:
            target = current.readlink()
        except OSError as exc:
            _raise_inspection_error(current, exc)
        if not target.is_absolute():
            target = current.parent / target
        yield target
        current = target


def _names_equivalent_on_volume(
    first_text: str, second_text: str, *, scratch: Path
) -> bool:
    """Return whether the volume equates two filenames."""
    try:
        with tempfile.TemporaryDirectory(dir=scratch) as probe_text:
            probe_dir = Path(probe_text)
            (probe_dir / second_text).write_text("", encoding="utf-8")
            return _lstat(probe_dir / first_text) is not None
    except (OSError, ValueError) as exc:
        msg = (
            "Could not compare additional file source names "
            f"{first_text!r} and {second_text!r} on the staging volume: {exc}"
        )
        raise ActionError(msg) from exc


def _names_dist_xml_entry(candidate: Path, dist_xml: Path, *, scratch: Path) -> bool:
    """Return whether ``candidate`` names the dist.xml entry itself.

    The parent directories are compared after resolution, and the final
    component through the volume's own filename equivalence. A spelling the
    volume treats as the same entry is rejected; a hard link with its own
    directory entry, or a symlink target, is not.
    """
    if not _same_directory(candidate.parent, dist_xml.parent):
        return False
    if candidate.name == dist_xml.name:
        return True
    if not _same_entry(candidate, dist_xml):
        return False
    return _names_equivalent_on_volume(candidate.name, dist_xml.name, scratch=scratch)


def _candidate_key(path: Path) -> tuple[Path, str]:
    """Return a traversal key that keeps distinct parent locations apart.

    The parent is resolved so cycles that spell the same link through ``..``
    share a key, while the raw final component keeps two entries beneath
    different directories distinct even when their lexical spellings agree.
    """
    parent = path.parent
    resolved_parent = _resolved(parent)
    base = resolved_parent if resolved_parent is not None else _link_key(parent)
    return (base, path.name)


def _candidate_touches_reset(
    candidate: Path,
    reset_dirs: typ.Sequence[Path],
    dist_xml: Path,
    *,
    scratch: Path,
) -> bool:
    """Return whether ``candidate`` names a reset entry or an alias of one."""
    if _is_reset_path(candidate, reset_dirs, dist_xml):
        return True
    if _names_dist_xml_entry(candidate, dist_xml, scratch=scratch):
        return True
    resolved = _resolved(candidate)
    if resolved is not None and _is_reset_path(resolved, reset_dirs, dist_xml):
        return True
    return any(_same_entry(candidate, directory) for directory in reset_dirs)


def _neighbours(candidate: Path) -> typ.Iterator[Path]:
    """Yield the ancestors and symlink targets of ``candidate``."""
    yield from candidate.parents
    yield from _symlink_targets(candidate)


def _path_touches_reset(
    path: Path,
    reset_dirs: typ.Sequence[Path],
    dist_xml: Path,
    *,
    scratch: Path,
) -> bool:
    """Return whether ``path`` or any link or ancestor touches a reset path."""
    pending = [path]
    visited: set[tuple[Path, str]] = set()
    while pending:
        candidate = pending.pop()
        key = _candidate_key(candidate)
        if key in visited:
            continue
        visited.add(key)
        if _candidate_touches_reset(candidate, reset_dirs, dist_xml, scratch=scratch):
            return True
        pending.extend(_neighbours(candidate))
    return False
