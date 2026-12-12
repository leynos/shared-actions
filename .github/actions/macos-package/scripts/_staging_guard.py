"""Reject additional-file sources that the staging reset would delete.

The reset removes ``pkgroot``, ``build``, ``Resources`` and ``dist.xml``
beneath the action's ``.macos-package`` work directory. This module walks each
supplied source, its ancestors, its symlink hops and each hop's ancestors,
comparing staging entries by directory-entry identity rather than by resolved
target. A relative cycle terminates because link keys are normalized and the
walk is bounded.

Filesystem queries come from an injected
:class:`~_filesystem_inspection.Inspection`. Absence is a non-match; other
inspection failures become ``ActionError`` naming the path, so an unreadable
source is never silently accepted. Name-equivalence probes may create and
remove temporary entries beneath the staging root.
"""

from __future__ import annotations

import dataclasses
import os
import stat
import typing as typ
from pathlib import Path

from _utils import ActionError

if typ.TYPE_CHECKING:
    from _filesystem_inspection import Inspection, VolumeProber

__all__ = ["reject_staging_sources"]

_RESET_DIRECTORY_NAMES = ("pkgroot", "build", "Resources")
_MAX_LINK_HOPS = 64


@dataclasses.dataclass(frozen=True)
class _StagingPaths:
    """Staging entries the reset removes."""

    reset_dirs: tuple[Path, ...]
    dist_xml: Path


def probe_dist_xml_name_equivalence(
    specs: typ.Sequence[tuple[str, str]],
    staging_root: Path,
    inspection: Inspection,
    prober: VolumeProber,
) -> dict[str, bool]:
    """Probe the dist.xml name comparisons the guard will need.

    This is the write-capable command phase: the prober creates and removes
    temporary entries beneath ``staging_root``. Pass the returned mapping to
    :func:`reject_staging_sources`, which then decides without writing.

    Parameters
    ----------
    specs : sequence of tuple[str, str]
        Source and destination text pairs; only the source is used.
    staging_root : pathlib.Path
        Resolved ``.macos-package`` work directory.
    inspection : Inspection
        Read-only filesystem queries.
    prober : VolumeProber
        Write-capable equivalence prober.

    Returns
    -------
    dict[str, bool]
        Candidate filename to the volume's name-equivalence answer.
    """
    expanded = [_expanded_source(source_text) for source_text, _ in specs]
    dist_xml = staging_root / "dist.xml"
    return _probe_dist_xml_names(expanded, dist_xml, inspection, prober)


def reject_staging_sources(
    specs: typ.Sequence[tuple[str, str]],
    staging_root: Path,
    inspection: Inspection,
    name_probes: typ.Mapping[str, bool],
) -> None:
    """Reject additional sources that the staging reset would delete.

    This is the read-only decision phase. The name-equivalence probes are
    computed beforehand by :func:`probe_dist_xml_name_equivalence` and passed
    in as ``name_probes``; this function performs no writes.

    Parameters
    ----------
    specs : sequence of tuple[str, str]
        Source and destination text pairs; only the source is used.
    staging_root : pathlib.Path
        Resolved ``.macos-package`` work directory whose entries are reset.
    inspection : Inspection
        Read-only filesystem queries for the payload volume.
    name_probes : mapping of str to bool
        Precomputed dist.xml name-equivalence answers.

    Raises
    ------
    ActionError
        When a source is inside a staging path or cannot be inspected.
    """
    staging = _StagingPaths(
        reset_dirs=tuple(staging_root / name for name in _RESET_DIRECTORY_NAMES),
        dist_xml=staging_root / "dist.xml",
    )
    for source_text in (text for text, _ in specs):
        supplied = _expanded_source(source_text)
        if _path_touches_reset(
            supplied,
            staging,
            inspection=inspection,
            name_probes=name_probes,
        ):
            msg = (
                "Additional file source must be outside the action staging "
                f"paths: {source_text}"
            )
            raise ActionError(msg)


def _probe_dist_xml_names(
    supplied_paths: typ.Sequence[Path],
    dist_xml: Path,
    inspection: Inspection,
    prober: VolumeProber,
) -> dict[str, bool]:
    """Probe each candidate name the dist.xml entry comparison needs.

    This is the write-capable phase: the prober creates and removes temporary
    entries beneath its scratch directory.
    """
    names = {
        candidate.name
        for path in supplied_paths
        for candidate in _iter_candidates(path, inspection)
        if _needs_dist_xml_name_probe(candidate, dist_xml, inspection)
    }
    return {
        name: prober.probe_names_equivalent(name, dist_xml.name)
        for name in sorted(names)
    }


def _expanded_source(source_text: str) -> Path:
    """Return the absolute supplied source path, reporting expansion errors."""
    try:
        return Path(source_text).expanduser().absolute()
    except (OSError, RuntimeError) as exc:
        msg = f"Additional file source could not be expanded: {source_text}: {exc}"
        raise ActionError(msg) from exc


def _same_entry(first: Path, second: Path, inspection: Inspection) -> bool:
    """Return whether two paths name the same entry, not following links."""
    first_stat = inspection.lstat(first)
    second_stat = inspection.lstat(second)
    if first_stat is None or second_stat is None:
        return False
    return os.path.samestat(first_stat, second_stat)


def _is_reset_path(candidate: Path, staging: _StagingPaths) -> bool:
    """Return whether the staging reset removes ``candidate``."""
    if candidate == staging.dist_xml:
        return True
    return any(
        candidate == directory or directory in candidate.parents
        for directory in staging.reset_dirs
    )


def _link_key(path: Path) -> Path:
    """Return a normalized key for cycle detection along a link chain."""
    return Path(os.path.normpath(path))


def _symlink_targets(path: Path, inspection: Inspection) -> typ.Iterator[Path]:
    """Yield each symlink target on the chain from ``path``.

    The entry type comes from ``inspection.lstat`` so an inspection failure is
    reported instead of ending the walk. Link paths are tracked in normalized
    form and the walk is bounded, so a relative cycle that spells the same
    entry through ``..`` terminates.
    """
    current = path
    seen: set[Path] = set()
    while True:
        status = inspection.lstat(current)
        if status is None or not stat.S_ISLNK(status.st_mode):
            break
        key = _link_key(current)
        if key in seen or len(seen) >= _MAX_LINK_HOPS:
            break
        seen.add(key)
        target = inspection.readlink(current)
        if not target.is_absolute():
            target = current.parent / target
        yield target
        current = target


def _needs_dist_xml_name_probe(
    candidate: Path, dist_xml: Path, inspection: Inspection
) -> bool:
    """Return whether the candidate needs a dist.xml name-equivalence probe."""
    if not inspection.same_directory(candidate.parent, dist_xml.parent):
        return False
    if candidate.name == dist_xml.name:
        return False
    return _same_entry(candidate, dist_xml, inspection)


def _names_dist_xml_entry(
    candidate: Path,
    dist_xml: Path,
    name_probes: typ.Mapping[str, bool],
    inspection: Inspection,
) -> bool:
    """Return whether ``candidate`` names the dist.xml entry itself.

    The parent directories are compared after resolution, and the final
    component through the precomputed volume name-equivalence result. A
    spelling the volume treats as the same entry is rejected; a hard link with
    its own directory entry, or a symlink target, is not.
    """
    if not inspection.same_directory(candidate.parent, dist_xml.parent):
        return False
    if candidate.name == dist_xml.name:
        return True
    return name_probes.get(candidate.name, False)


def _candidate_key(path: Path, inspection: Inspection) -> tuple[Path, str]:
    """Return a traversal key that keeps distinct parent locations apart.

    The parent is resolved so cycles that spell the same link through ``..``
    share a key, while the raw final component keeps two entries beneath
    different directories distinct even when their lexical spellings agree.
    """
    parent = path.parent
    resolved_parent = inspection.resolve(parent)
    base = resolved_parent if resolved_parent is not None else _link_key(parent)
    return (base, path.name)


def _candidate_touches_reset(
    candidate: Path,
    staging: _StagingPaths,
    name_probes: typ.Mapping[str, bool],
    inspection: Inspection,
) -> bool:
    """Return whether ``candidate`` names a reset entry or an alias of one."""
    if _is_reset_path(candidate, staging):
        return True
    if _names_dist_xml_entry(candidate, staging.dist_xml, name_probes, inspection):
        return True
    resolved = inspection.resolve(candidate)
    if resolved is not None and _is_reset_path(resolved, staging):
        return True
    return any(
        _same_entry(candidate, directory, inspection)
        for directory in staging.reset_dirs
    )


def _new_parents(candidate: Path, expanded: set[Path]) -> list[Path]:
    """Return lexical parents not yet queued for inspection.

    The raw spelling is the key: normalizing ``..`` across a symlink can
    collapse a route that reaches staging into an unrelated parent and hide
    the symlink that needs inspection.
    """
    parents: list[Path] = []
    for parent in candidate.parents:
        if parent in expanded:
            continue
        expanded.add(parent)
        parents.append(parent)
    return parents


def _iter_candidates(path: Path, inspection: Inspection) -> typ.Iterator[Path]:
    """Yield ``path``, its ancestors and every symlink hop.

    A route whose resolved parent and final component were already visited is
    not yielded again, but its lexical ancestors are still queued: the route's
    own spelling can pass through a staging symlink that an equivalent entry
    reached by another spelling would otherwise hide. Symlink hops are only
    expanded for newly visited routes, so cycle detection and the hop bound
    still terminate the walk.
    """
    pending = [path]
    visited: set[tuple[Path, str]] = set()
    expanded_parents: set[Path] = set()
    while pending:
        candidate = pending.pop()
        key = _candidate_key(candidate, inspection)
        if key in visited:
            pending.extend(_new_parents(candidate, expanded_parents))
            continue
        visited.add(key)
        yield candidate
        pending.extend(_new_parents(candidate, expanded_parents))
        pending.extend(_symlink_targets(candidate, inspection))


def _path_touches_reset(
    path: Path,
    staging: _StagingPaths,
    *,
    inspection: Inspection,
    name_probes: typ.Mapping[str, bool],
) -> bool:
    """Return whether ``path`` or any link or ancestor touches a reset path."""
    return any(
        _candidate_touches_reset(candidate, staging, name_probes, inspection)
        for candidate in _iter_candidates(path, inspection)
    )
