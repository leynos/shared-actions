"""Compose the nFPM contents for a Linux package.

``package.py`` calls this module to build the binary, licence, man-page and
caller-supplied additional-file entries before writing the nFPM manifest.
"""

from __future__ import annotations

import gzip
import os
import posixpath
import re
import stat
import typing as typ
from pathlib import Path, PurePosixPath

try:
    from .packaging_errors import PackagingError
    from .script_utils import ensure_directory, ensure_exists
except ImportError:  # pragma: no cover - fallback for direct execution
    from packaging_errors import PackagingError
    from script_utils import ensure_directory, ensure_exists

if typ.TYPE_CHECKING:
    import collections.abc as cabc

SECTION_RE = re.compile(r"\.(\d[\w-]*)($|\.gz$)")


def infer_section(path: Path, default: str) -> str:
    """Extract the manpage section from ``path`` or fall back to ``default``.

    Parameters
    ----------
    path : Path
        Man page path whose final name may carry a ``.<section>`` suffix.
    default : str
        Section returned when the name has no section suffix.

    Returns
    -------
    str
        Inferred section, or *default*.

    Examples
    --------
    >>> infer_section(Path("toy.1.gz"), "8")
    '1'
    """
    match = SECTION_RE.search(path.name)
    return match.group(1) if match else default


def stem_without_section(filename: str) -> str:
    """Drop a trailing ``.<section>(.gz)?`` suffix once.

    Parameters
    ----------
    filename : str
        Man page file name.

    Returns
    -------
    str
        Name with the section and optional ``.gz`` suffix removed.

    Examples
    --------
    >>> stem_without_section("toy.1.gz")
    'toy'
    """
    name = filename.removesuffix(".gz")
    return SECTION_RE.sub("", name)


def _planned_gz_path(src: Path, dst_dir: Path) -> Path:
    """Return the path ``ensure_gz`` would use for *src*."""
    return src if src.suffix == ".gz" else dst_dir / f"{src.name}.gz"


def ensure_gz(src: Path, dst_dir: Path) -> Path:
    """Return a gzipped path in ``dst_dir`` for ``src``.

    Parameters
    ----------
    src : Path
        Source man page.
    dst_dir : Path
        Directory used to stage a gzipped copy.

    Returns
    -------
    Path
        ``src`` when already gzipped, otherwise the staged ``.gz`` path.

    Examples
    --------
    >>> ensure_gz(Path("toy.1.gz"), Path("stage")) == Path("toy.1.gz")
    True
    """
    gz_path = _planned_gz_path(src, dst_dir)
    if src.suffix == ".gz":
        return gz_path
    ensure_directory(dst_dir)
    with (
        src.open("rb") as fin,
        gz_path.open("wb") as fout,
        gzip.GzipFile(
            filename="",
            fileobj=fout,
            mode="wb",
            mtime=0,
            compresslevel=9,
        ) as gz,
    ):
        gz.write(fin.read())
    return gz_path


def build_man_entries(
    man_sources: list[Path],
    default_section: str,
    stage_dir: Path,
) -> list[dict[str, typ.Any]]:
    """Return nFPM ``contents`` entries for the provided man pages.

    Parameters
    ----------
    man_sources : list[Path]
        Man page files to install.
    default_section : str
        Section used when a source name has no numeric suffix.
    stage_dir : Path
        Directory used to stage gzipped copies.

    Returns
    -------
    list[dict[str, Any]]
        nFPM content entries with ``src``, ``dst`` and ``file_info`` keys.

    Raises
    ------
    typer.Exit
        If a man page source does not exist.

    Examples
    --------
    >>> import tempfile
    >>> with tempfile.TemporaryDirectory() as td:
    ...     source = Path(td) / "toy.1"
    ...     _ = source.write_text(".TH toy 1")
    ...     entries = build_man_entries([source], "1", Path(td) / "stage")
    ...     entries[0]["dst"]
    '/usr/share/man/man1/toy.1.gz'
    """
    if not man_sources:
        return []

    entries: list[dict[str, typ.Any]] = []
    stage = ensure_directory(stage_dir)
    for src in man_sources:
        ensure_exists(src, "manpage not found")
        section = infer_section(src, default_section)
        base_no_section = stem_without_section(src.name)
        dest_filename = f"{base_no_section}.{section}.gz"
        dest_path = f"/usr/share/man/man{section}/{dest_filename}"
        gz = ensure_gz(src, stage)
        entries.append(
            {
                "src": gz.as_posix(),
                "dst": dest_path,
                "file_info": {"mode": "0644"},
            }
        )
    return entries


def _parse_additional_file(spec: str) -> tuple[Path, str]:
    """Split one ``source|destination`` mapping into its parts."""
    source_text, separator, destination_text = spec.partition("|")
    if not separator:
        raise PackagingError.invalid_additional_file(
            spec, "expected 'source|destination'"
        )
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


def _destination_conflicts(destination: str, used: cabc.Iterable[str]) -> bool:
    """Return whether *destination* duplicates or contains an assigned path."""
    path = PurePosixPath(destination)
    for other in used:
        other_path = PurePosixPath(other)
        if path == other_path:
            return True
        if path in other_path.parents or other_path in path.parents:
            return True
    return False


def _additional_source_paths(values: list[str] | None) -> list[Path]:
    """Return resolved additional sources without building package entries."""
    sources: list[Path] = []
    for raw in values or []:
        spec = raw.strip()
        if not spec:
            continue
        source, _ = _parse_additional_file(spec)
        resolved, _ = _resolve_additional_source(spec, source)
        sources.append(resolved)
    return sources


def _matches_planned_output(source: Path, output: Path) -> bool:
    """Return whether *source* aliases *output* by path or inode."""
    return source.resolve() == output.resolve() or (
        output.exists() and source.samefile(output)
    )


def _reject_man_stage_collisions(
    man_sources: list[Path],
    man_stage: Path,
    additional_files: list[str] | None,
) -> None:
    """Raise when man staging would overwrite an additional source."""
    planned_outputs = [
        _planned_gz_path(source, man_stage)
        for source in man_sources
        if source.suffix != ".gz"
    ]
    for source in _additional_source_paths(additional_files):
        if any(_matches_planned_output(source, output) for output in planned_outputs):
            raise PackagingError.man_stage_collision(source)


def coerce_additional_files(
    env_var: str, *, override: str | None = None
) -> list[str] | None:
    """Return non-blank ``source|destination`` lines from *env_var* or *override*.

    Parameters
    ----------
    env_var : str
        Environment variable holding one mapping per line.
    override : str | None, optional
        Scalar command-line value that takes precedence over the environment.

    Returns
    -------
    list[str] | None
        Stripped non-blank lines, or ``None`` when neither source has content.

    Examples
    --------
    >>> os.environ["TOY_FILES"] = "dist/toy.bash|/usr/share/toy.bash"
    >>> coerce_additional_files("TOY_FILES")
    ['dist/toy.bash|/usr/share/toy.bash']
    >>> coerce_additional_files("TOY_FILES", override="other|/usr/share/other")
    ['other|/usr/share/other']
    >>> del os.environ["TOY_FILES"]
    """
    raw = override if override is not None else os.environ.get(env_var)
    if raw is None:
        return None
    specs = [line.strip() for line in raw.splitlines() if line.strip()]
    return specs or None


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
    source file. Sources may be
    relative to the current directory or absolute, including paths and symlink
    targets outside the project directory.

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
    ...     [f"{__file__}|/usr/share/package_contents.py"]
    ... )
    >>> entries[0]["dst"]
    '/usr/share/package_contents.py'
    """
    used = {posixpath.normpath(entry) for entry in reserved_destinations}
    entries: list[dict[str, typ.Any]] = []
    for raw in values or []:
        spec = raw.strip()
        if not spec:
            continue
        source, destination = _parse_additional_file(spec)
        resolved, mode = _resolve_additional_source(spec, source)
        install_path = _validate_additional_destination(spec, destination)
        if _destination_conflicts(install_path, used):
            raise PackagingError.additional_destination_collision(spec, install_path)
        used.add(install_path)
        width = 5 if mode > 0o777 else 4
        entries.append(
            {
                "src": resolved.as_posix(),
                "dst": install_path,
                "file_info": {"mode": format(mode, f"0{width}o")},
            }
        )
    return entries


class PackageContentsSpec(typ.NamedTuple):
    """Inputs required to assemble the nFPM package contents.

    Attributes
    ----------
    bin_path : Path
        Built binary installed as ``/usr/bin/<bin_name>``.
    bin_name : str
        Installed binary name.
    package_name : str
        Package identifier used for the licence destination.
    man_sources : list[Path]
        Man page sources to gzip and install.
    man_section : str
        Section used when a man page name has no numeric suffix.
    man_stage : Path
        Directory used to stage gzipped man pages.
    additional_files : list[str] | None
        ``source|destination`` mappings supplied by the caller.

    Examples
    --------
    >>> spec = PackageContentsSpec(
    ...     bin_path=Path("target/release/toy"),
    ...     bin_name="toy",
    ...     package_name="toy",
    ...     man_sources=[],
    ...     man_section="1",
    ...     man_stage=Path("dist/.man"),
    ...     additional_files=None,
    ... )
    >>> spec.bin_name
    'toy'
    """

    bin_path: Path
    bin_name: str
    package_name: str
    man_sources: list[Path]
    man_section: str
    man_stage: Path
    additional_files: list[str] | None


def build_package_contents(
    spec: PackageContentsSpec,
) -> list[dict[str, typ.Any]]:
    """Return the nFPM ``contents`` entries for every packaged file.

    The binary and optional project licence are added first, followed by man
    pages and caller-supplied additional files. Additional destinations are
    checked against every destination already assigned.

    Parameters
    ----------
    spec : PackageContentsSpec
        Paths and caller mappings that describe the package payload.

    Returns
    -------
    list[dict[str, Any]]
        nFPM content entries with ``src``, ``dst`` and ``file_info`` keys.

    Raises
    ------
    PackagingError
        If an additional file mapping is invalid.
    typer.Exit
        If a man page listed in ``spec.man_sources`` does not exist.

    Examples
    --------
    >>> contents = build_package_contents(
    ...     PackageContentsSpec(
    ...         bin_path=Path("target/release/toy"),
    ...         bin_name="toy",
    ...         package_name="toy",
    ...         man_sources=[],
    ...         man_section="1",
    ...         man_stage=Path("dist/.man"),
    ...         additional_files=None,
    ...     )
    ... )
    >>> contents[0]["dst"]
    '/usr/bin/toy'
    """
    contents: list[dict[str, typ.Any]] = [
        {
            "src": spec.bin_path.as_posix(),
            "dst": f"/usr/bin/{spec.bin_name}",
            "file_info": {"mode": "0755"},
        }
    ]
    license_file = Path("LICENSE")
    if license_file.exists():
        contents.append(
            {
                "src": license_file.as_posix(),
                "dst": f"/usr/share/doc/{spec.package_name}/copyright",
                "file_info": {"mode": "0644"},
            }
        )

    _reject_man_stage_collisions(
        spec.man_sources, spec.man_stage, spec.additional_files
    )
    man_entries = build_man_entries(spec.man_sources, spec.man_section, spec.man_stage)
    contents.extend(man_entries)
    reserved_destinations = [str(entry["dst"]) for entry in contents]
    contents.extend(
        build_additional_entries(
            spec.additional_files, reserved_destinations=reserved_destinations
        )
    )
    return contents


__all__ = [
    "PackageContentsSpec",
    "build_additional_entries",
    "build_man_entries",
    "build_package_contents",
    "coerce_additional_files",
    "ensure_gz",
    "infer_section",
    "stem_without_section",
]
