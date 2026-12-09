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


def _terminal_component(destination: str) -> str:
    """Return the final path component, ignoring trailing slashes."""
    return destination.rstrip("/").rsplit("/", 1)[-1]


def _validate_additional_destination(spec: str, destination: str) -> str:
    """Return *destination* normalized, rejecting unsafe install paths."""
    normalized = posixpath.normpath(destination)
    path = PurePosixPath(normalized)
    terminal = _terminal_component(destination)
    rules = (
        (not path.is_absolute(), "destination must be absolute"),
        (terminal in {".", ".."}, "destination must name a file"),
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


class AdditionalFile(typ.NamedTuple):
    """One resolved ``source|destination`` mapping.

    Attributes
    ----------
    spec : str
        Original mapping text, used in diagnostics.
    source : Path
        Resolved regular-file source.
    install_path : str
        Lexically normalized absolute destination.
    mode : int
        Source permission bits, including special bits.
    """

    spec: str
    source: Path
    install_path: str
    mode: int


def resolve_additional_sources(value: list[str] | None) -> list[AdditionalFile]:
    """Resolve every mapping in *value* into a validated install entry.

    Parameters
    ----------
    value : list[str] | None
        Mapping lines to parse. Blank entries are ignored and ``None`` yields
        no entries.

    Returns
    -------
    list[AdditionalFile]
        One resolved mapping per non-blank line, in input order.

    Raises
    ------
    PackagingError
        If a mapping is malformed, a source is missing or not a regular file,
        or a destination is unsafe.

    Examples
    --------
    >>> sources = resolve_additional_sources(
    ...     [f"{__file__}|/usr/share/additional_files.py"]
    ... )
    >>> sources[0].install_path
    '/usr/share/additional_files.py'
    """
    sources: list[AdditionalFile] = []
    for spec in _non_blank(value):
        source, destination = _parse_additional_file(spec)
        resolved, mode = _resolve_additional_source(spec, source)
        install_path = _validate_additional_destination(spec, destination)
        sources.append(AdditionalFile(spec, resolved, install_path, mode))
    return sources


def _file_mode(mode: int) -> str:
    """Return *mode* as an nFPM octal string, preserving special bits."""
    width = 5 if mode > 0o777 else 4
    return format(mode, f"0{width}o")


def build_additional_entries(
    sources: cabc.Iterable[AdditionalFile],
    *,
    reserved_destinations: cabc.Iterable[str] = (),
) -> list[dict[str, typ.Any]]:
    """Return nFPM ``contents`` entries for resolved *sources*.

    The function performs no filesystem access: sources must already be
    resolved by :func:`resolve_additional_sources`. Destinations must neither
    duplicate, contain, nor be contained by a reserved or additional
    destination. Collision checks use the normalized install paths, so internal
    ``..`` segments have already been folded. Permission bits come from each
    resolved source.

    Parameters
    ----------
    sources : Iterable[AdditionalFile]
        Resolved mappings, in the order entries should be built.
    reserved_destinations : Iterable[str], optional
        Destinations already assigned by the binary, licence or man pages.

    Returns
    -------
    list[dict[str, Any]]
        nFPM content entries with ``src``, ``dst`` and ``file_info`` keys.

    Raises
    ------
    PackagingError
        If a destination conflicts with an assigned path.

    Examples
    --------
    >>> entry = AdditionalFile("toy", Path("/tmp/toy"), "/usr/share/toy", 0o644)
    >>> build_additional_entries([entry])[0]["dst"]
    '/usr/share/toy'
    """
    used = {posixpath.normpath(entry) for entry in reserved_destinations}
    entries: list[dict[str, typ.Any]] = []
    for item in sources:
        if _destination_conflicts(item.install_path, used):
            raise PackagingError.additional_destination_collision(
                item.spec, item.install_path
            )
        used.add(item.install_path)
        entries.append(
            {
                "src": item.source.as_posix(),
                "dst": item.install_path,
                "file_info": {"mode": _file_mode(item.mode)},
            }
        )
    return entries


__all__ = [
    "AdditionalFile",
    "build_additional_entries",
    "coerce_additional_files",
    "resolve_additional_sources",
]
