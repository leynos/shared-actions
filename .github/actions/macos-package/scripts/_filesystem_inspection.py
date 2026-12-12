"""Filesystem inspection and volume probing for the staging guard.

The staging guard and destination checks ask this module whether entries
exist, resolve, share a directory, or have equivalent names; they do not touch
the filesystem themselves. Two protocols keep read-only and write-capable
operations apart:

- :class:`Inspection` holds read-only queries. :class:`VolumeInspector`
  implements it for the payload volume and never creates or removes entries.
- :class:`VolumeProber` holds the equivalence probes.
  :class:`ScratchProber` implements it by creating and removing temporary
  entries beneath a configured scratch directory.

Tests can pass a small stub for either protocol instead of mutating
``pathlib``.

Absence (``ENOENT``/``ENOTDIR``) and unresolvable link chains
(``ELOOP``/``ENAMETOOLONG``) are ordinary non-matches. Every other inspection
failure becomes ``ActionError`` naming the path, so the guard fails closed.
Probe methods write only beneath the scratch directory and remove their
temporary tree before returning.
"""

from __future__ import annotations

import errno
import tempfile
import typing as typ
from pathlib import Path

from _utils import ActionError

if typ.TYPE_CHECKING:
    import os

__all__ = [
    "Inspection",
    "ScratchProber",
    "VolumeInspector",
    "VolumeProber",
]

_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR})
_UNRESOLVABLE_ERRNOS = frozenset({errno.ELOOP, errno.ENAMETOOLONG})


class Inspection(typ.Protocol):
    """Read-only filesystem queries used by the staging guard."""

    def lstat(self, path: Path) -> os.stat_result | None:
        """Return the entry's status without following it.

        Parameters
        ----------
        path : pathlib.Path
            Entry to inspect.

        Returns
        -------
        os.stat_result | None
            The entry's status, or ``None`` when the entry is absent
            (``ENOENT``/``ENOTDIR``).

        Raises
        ------
        ActionError
            When the entry exists but cannot be inspected.
        """
        ...

    def resolve(self, path: Path) -> Path | None:
        """Return ``path`` with symlinks resolved.

        Parameters
        ----------
        path : pathlib.Path
            Path to resolve.

        Returns
        -------
        pathlib.Path | None
            The resolved path, or ``None`` for a link cycle or over-long link
            chain (``ELOOP``/``ENAMETOOLONG``, or ``RuntimeError`` on older
            interpreters).

        Raises
        ------
        ActionError
            When resolution fails for any other filesystem reason.
        """
        ...

    def readlink(self, path: Path) -> Path:
        """Return the symlink target of ``path``.

        Parameters
        ----------
        path : pathlib.Path
            Symbolic link to read.

        Returns
        -------
        pathlib.Path
            The target exactly as stored, without resolving it.

        Raises
        ------
        ActionError
            When the link cannot be read.
        """
        ...

    def same_directory(self, first: Path, second: Path) -> bool:
        """Return whether two paths resolve to the same directory.

        Parameters
        ----------
        first, second : pathlib.Path
            Directories to compare.

        Returns
        -------
        bool
            ``True`` when both paths name the same directory; ``False`` when
            either is absent.

        Raises
        ------
        ActionError
            When an existing path cannot be inspected.
        """
        ...


class VolumeProber(typ.Protocol):
    """Write-capable equivalence probes on the payload volume.

    Each probe creates a temporary tree beneath the implementation's scratch
    directory, removes it before returning, and never modifies the probed
    paths themselves.
    """

    def probe_names_equivalent(self, first_text: str, second_text: str) -> bool:
        """Return whether the volume equates two filenames.

        Parameters
        ----------
        first_text, second_text : str
            Filenames to compare under the volume's rules.

        Returns
        -------
        bool
            ``True`` when the volume treats the names as the same entry.

        Raises
        ------
        ActionError
            When the temporary probe tree cannot be created or inspected.
        """
        ...

    def probe_paths_equivalent(
        self, first: Path, second: Path, *, prefix: Path
    ) -> bool:
        """Return whether two destinations beneath ``prefix`` are one entry.

        Parameters
        ----------
        first, second : pathlib.Path
            Absolute destinations beneath ``prefix``.
        prefix : pathlib.Path
            Install prefix shared by both destinations.

        Returns
        -------
        bool
            ``True`` when the volume treats the destinations as one entry.

        Raises
        ------
        ActionError
            When a path is outside ``prefix`` or the temporary probe tree
            cannot be created or inspected.
        """
        ...


def _raise_inspection_error(path: Path, exc: OSError) -> typ.NoReturn:
    """Report a filesystem failure while inspecting the payload volume."""
    msg = f"Could not inspect additional file source path {path}: {exc}"
    raise ActionError(msg) from exc


class VolumeInspector:
    """Read-only inspection of the payload volume.

    This class never creates, modifies or removes entries.
    """

    def lstat(self, path: Path) -> os.stat_result | None:
        """Return the entry's status without following it.

        Parameters
        ----------
        path : pathlib.Path
            Entry to inspect.

        Returns
        -------
        os.stat_result | None
            The entry's status, or ``None`` when it is absent.

        Raises
        ------
        ActionError
            When the entry exists but cannot be inspected.
        """
        try:
            return path.lstat()
        except OSError as exc:
            if exc.errno in _ABSENT_ERRNOS:
                return None
            _raise_inspection_error(path, exc)

    def resolve(self, path: Path) -> Path | None:
        """Return ``path`` with symlinks resolved.

        Parameters
        ----------
        path : pathlib.Path
            Path to resolve.

        Returns
        -------
        pathlib.Path | None
            The resolved path, or ``None`` for a link cycle or over-long link
            chain.

        Raises
        ------
        ActionError
            When resolution fails for any other filesystem reason.
        """
        try:
            return path.resolve()
        except RuntimeError:
            return None
        except OSError as exc:
            if exc.errno in _UNRESOLVABLE_ERRNOS:
                return None
            _raise_inspection_error(path, exc)

    def readlink(self, path: Path) -> Path:
        """Read the target stored in a symbolic link.

        Parameters
        ----------
        path : pathlib.Path
            The link to read; a non-link or unreadable path raises.

        Returns
        -------
        pathlib.Path
            The stored target. It is not resolved.

        Raises
        ------
        ActionError
            If the link cannot be read.
        """
        try:
            return path.readlink()
        except OSError as exc:
            _raise_inspection_error(path, exc)

    def same_directory(self, first: Path, second: Path) -> bool:
        """Return whether two paths resolve to the same directory.

        Parameters
        ----------
        first, second : pathlib.Path
            Directories to compare.

        Returns
        -------
        bool
            ``True`` when both name the same directory; ``False`` when either
            is absent.

        Raises
        ------
        ActionError
            When an existing path cannot be inspected.
        """
        try:
            return first.samefile(second)
        except OSError as exc:
            if exc.errno in _ABSENT_ERRNOS:
                return False
            _raise_inspection_error(first, exc)


class ScratchProber:
    """Probe equivalence by writing a temporary tree beneath ``scratch``.

    Parameters
    ----------
    scratch : pathlib.Path
        Existing directory on the payload volume. Each probe creates and
        removes a temporary tree beneath it.
    inspector : Inspection
        Read-only inspection used to look up the probed entries.
    """

    def __init__(self, scratch: Path, inspector: Inspection) -> None:
        """Store the scratch directory and read-only inspector."""
        self.scratch = scratch
        self.inspector = inspector

    def probe_names_equivalent(self, first_text: str, second_text: str) -> bool:
        """Return whether the volume equates two filenames.

        Creates a temporary tree beneath the scratch directory and removes it
        before returning.

        Parameters
        ----------
        first_text, second_text : str
            Filenames to compare under the volume's rules.

        Returns
        -------
        bool
            ``True`` when the volume treats the names as the same entry.

        Raises
        ------
        ActionError
            When the temporary probe tree cannot be created or inspected.
        """
        try:
            with tempfile.TemporaryDirectory(dir=self.scratch) as probe_text:
                probe_dir = Path(probe_text)
                (probe_dir / second_text).write_text("", encoding="utf-8")
                return self.inspector.lstat(probe_dir / first_text) is not None
        except (OSError, ValueError) as exc:
            msg = (
                "Could not compare additional file source names "
                f"{first_text!r} and {second_text!r} on the staging volume: {exc}"
            )
            raise ActionError(msg) from exc

    def probe_paths_equivalent(
        self, first: Path, second: Path, *, prefix: Path
    ) -> bool:
        """Return whether two destinations beneath ``prefix`` are one entry.

        Creates a temporary tree beneath the scratch directory and removes it
        before returning.

        Parameters
        ----------
        first, second : pathlib.Path
            Absolute destinations beneath ``prefix``.
        prefix : pathlib.Path
            Install prefix shared by both destinations.

        Returns
        -------
        bool
            ``True`` when the volume treats the destinations as one entry.

        Raises
        ------
        ActionError
            When a path is outside ``prefix`` or the temporary probe tree
            cannot be created or inspected.
        """
        try:
            first_relative = first.relative_to(prefix)
            second_relative = second.relative_to(prefix)
            with tempfile.TemporaryDirectory(dir=self.scratch) as probe_text:
                probe_dir = Path(probe_text)
                candidate = probe_dir / first_relative
                candidate.parent.mkdir(parents=True, exist_ok=True)
                candidate.write_text("", encoding="utf-8")
                return self.inspector.lstat(probe_dir / second_relative) is not None
        except (OSError, ValueError) as exc:
            msg = (
                f"Could not compare {first} with {second} on the payload volume: {exc}"
            )
            raise ActionError(msg) from exc
