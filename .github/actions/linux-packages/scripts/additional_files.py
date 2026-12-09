"""Parse and validate caller-supplied additional package files."""

from __future__ import annotations

import posixpath
import stat
import typing as typ
from pathlib import Path, PurePosixPath

try:
    from .packaging_errors import PackagingError
except ImportError:  # pragma: no cover - fallback for direct execution
    from packaging_errors import PackagingError

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _non_blank(values: cabc.Iterable[str] | None) -> cabc.Iterator[str]:
    """Yield stripped mapping text, skipping blank lines."""
    for raw in values or ():
        spec = raw.strip()
        if spec:
            yield spec


def coerce_additional_files(value: str | None) -> list[str] | None:
    """Split *value* into non-blank ``source|destination`` lines.

    Parameters
    ----------
    value : str | None
        Scalar mapping text, typically supplied by the CLI or environment.

    Returns
    -------
    list[str] | None
        Stripped non-blank lines, or ``None`` when *value* has no content.

    Examples
    --------
    >>> coerce_additional_files("dist/toy.bash|/usr/share/toy.bash")
    ['dist/toy.bash|/usr/share/toy.bash']
    >>> coerce_additional_files(None) is None
    True
    """
    if value is None:
        return None
    specs = list(_non_blank(value.splitlines()))
    return specs or None


def _parse_additional_file(spec: str) -> tuple[Path, str]:
    """Split one ``source|destination`` mapping into its parts."""
    source_text, separator, destination_text = spec.partition("|")
    if not separator:
        raise PackagingError.invalid_additional_file(
            spec, "expected 'source|destination'"
        )
    return _mapping_parts(spec, source_text, destination_text)


def _mapping_parts(
    spec: str, source_text: str, destination_text: str
) -> tuple[Path, str]:
    """Validate and trim the two parts of one mapping."""
    source_text = source_text.strip()
    destination_text = destination_text.strip()
    if not source_text or not destination_text:
        raise PackagingError.invalid_additional_file(
            spec, "source and destination are required"
        )
    if "|" in destination_text:
        raise PackagingError.invalid_additional_file(
            spec, "destination must not contain '|'"
        )
    return Path(source_text), destination_text


def _resolve_additional_source(spec: str, source: Path) -> tuple[Path, int]:
    """Resolve *source* strictly and return it with its permission bits."""
    try:
        resolved = source.resolve(strict=True)
        mode = stat.S_IMODE(resolved.stat().st_mode)
    except (OSError, RuntimeError) as exc:
        raise PackagingError.missing_additional_source(spec, source) from exc
    if not resolved.is_file():
        raise PackagingError.additional_source_not_file(spec, source)
    return resolved, mode


def _validate_additional_destination(spec: str, destination: str) -> str:
    """Return *destination* normalized, rejecting unsafe install paths."""
    normalized = posixpath.normpath(destination)
    path = PurePosixPath(normalized)
    rules = (
        (not path.is_absolute(), "destination must be absolute"),
        (not path.name, "destination must name a file"),
        (destination.startswith("//"), "destination must not start with '//'"),
        (destination.endswith("/"), "destination must not end with '/'"),
    )
    for invalid, reason in rules:
        if invalid:
            raise PackagingError.invalid_additional_file(spec, reason)
    return normalized


def _paths_are_related(path: PurePosixPath, other: PurePosixPath) -> bool:
    """Return whether one path equals or contains the other."""
    return path == other or path in other.parents or other in path.parents


def _destination_conflicts(destination: str, used: cabc.Iterable[str]) -> bool:
    """Return whether *destination* duplicates or contains an assigned path."""
    path = PurePosixPath(destination)
    return any(_paths_are_related(path, PurePosixPath(other)) for other in used)


def additional_source_paths(values: list[str] | None) -> list[Path]:
    """Return resolved additional sources without building package entries."""
    sources: list[Path] = []
    for spec in _non_blank(values):
        source, _ = _parse_additional_file(spec)
        resolved, _ = _resolve_additional_source(spec, source)
        sources.append(resolved)
    return sources


def _file_mode(mode: int) -> str:
    """Return *mode* as an nFPM octal string, preserving special bits."""
    width = 5 if mode > 0o777 else 4
    return format(mode, f"0{width}o")


def _additional_entry(spec: str, used: set[str]) -> dict[str, typ.Any]:
    """Return one nFPM entry for *spec*, recording its destination."""
    source, destination = _parse_additional_file(spec)
    resolved, mode = _resolve_additional_source(spec, source)
    install_path = _validate_additional_destination(spec, destination)
    if _destination_conflicts(install_path, used):
        raise PackagingError.additional_destination_collision(spec, install_path)
    used.add(install_path)
    return {
        "src": resolved.as_posix(),
        "dst": install_path,
        "file_info": {"mode": _file_mode(mode)},
    }


def build_additional_entries(
    values: list[str] | None,
    *,
    reserved_destinations: cabc.Iterable[str] = (),
) -> list[dict[str, typ.Any]]:
    """Return nFPM ``contents`` entries for ``source|destination`` mappings.

    Each non-blank entry maps one source file to an absolute install path.
    Sources are resolved strictly, so a symlink to a regular file is accepted
    while broken links and directories are rejected. Destinations must be
    absolute, name a file, avoid a leading ``//``, and neither duplicate,
    contain, nor be contained by a reserved or additional destination.
    Destinations are lexically normalized before collision checks, so ``..``
    segments are folded rather than rejected. Permission bits come from the
    source file. Sources may be relative to the current directory or absolute,
    including paths and symlink targets outside the project directory.

    Parameters
    ----------
    values : list[str] | None
        Mappings to parse. Blank entries are ignored and ``None`` yields no
        entries.
    reserved_destinations : Iterable[str], optional
        Destinations already assigned by the binary, licence or man pages.

    Returns
    -------
    list[dict[str, Any]]
        nFPM content entries with ``src``, ``dst`` and ``file_info`` keys.

    Raises
    ------
    PackagingError
        If a mapping is malformed, a source is missing or not a regular file,
        a destination is unsafe, or a destination conflicts with an assigned
        path.

    Examples
    --------
    >>> entries = build_additional_entries(
    ...     [f"{__file__}|/usr/share/additional_files.py"]
    ... )
    >>> entries[0]["dst"]
    '/usr/share/additional_files.py'
    """
    used = {posixpath.normpath(entry) for entry in reserved_destinations}
    return [_additional_entry(spec, used) for spec in _non_blank(values)]


__all__ = [
    "additional_source_paths",
    "build_additional_entries",
    "coerce_additional_files",
]
