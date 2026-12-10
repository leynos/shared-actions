"""Plan and stage man pages for the linux-packages action."""

from __future__ import annotations

import gzip
import re
import typing as typ
from pathlib import Path  # noqa: TC003 - doctest examples construct Paths

try:
    from .packaging_errors import PackagingError
    from .script_utils import ensure_directory
except ImportError:  # pragma: no cover - fallback for direct execution
    from packaging_errors import PackagingError
    from script_utils import ensure_directory

SECTION_RE = re.compile(r"\.(\d[\w-]*)($|\.gz$)")


class ManPagePlan(typ.NamedTuple):
    """One man page, its planned staged path, and its install destination.

    Attributes
    ----------
    source : Path
        Man page source file.
    staged : Path
        Path the source occupies in the package, gzipped when it was not
        already.
    destination : str
        Absolute install path under ``/usr/share/man``.
    """

    source: Path
    staged: Path
    destination: str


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


def planned_gz_path(source: Path, stage_dir: Path) -> Path:
    """Return the staged path for *source* without writing it.

    Parameters
    ----------
    source : Path
        Man page source.
    stage_dir : Path
        Directory used to stage gzipped copies.

    Returns
    -------
    Path
        ``source`` when already gzipped, otherwise the staged ``.gz`` path.

    Examples
    --------
    >>> planned_gz_path(Path("toy.1"), Path("stage"))
    PosixPath('stage/toy.1.gz')
    """
    return source if source.suffix == ".gz" else stage_dir / f"{source.name}.gz"


def _require_man_page(source: Path) -> None:
    """Raise when *source* is not an existing regular file."""
    try:
        exists = source.is_file()
    except OSError as exc:
        raise PackagingError.missing_man_page(source) from exc
    if not exists:
        raise PackagingError.missing_man_page(source)


def plan_man_pages(
    man_sources: list[Path],
    default_section: str,
    stage_dir: Path,
) -> list[ManPagePlan]:
    """Return staged paths and destinations for *man_sources* without writing.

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
    list[ManPagePlan]
        One plan per source, with its staged path and install destination.

    Raises
    ------
    PackagingError
        If a man page source is missing or is not a regular file.
    """
    plans: list[ManPagePlan] = []
    for source in man_sources:
        _require_man_page(source)
        section = infer_section(source, default_section)
        base_no_section = stem_without_section(source.name)
        destination = f"/usr/share/man/man{section}/{base_no_section}.{section}.gz"
        plans.append(
            ManPagePlan(
                source=source,
                staged=planned_gz_path(source, stage_dir),
                destination=destination,
            )
        )
    return plans


def _write_gzip(source: Path, destination: Path) -> None:
    """Write *source* gzipped to *destination* deterministically."""
    ensure_directory(destination.parent)
    with (
        source.open("rb") as fin,
        destination.open("wb") as fout,
        gzip.GzipFile(
            filename="",
            fileobj=fout,
            mode="wb",
            mtime=0,
            compresslevel=9,
        ) as gz,
    ):
        gz.write(fin.read())


def stage_man_pages(plans: list[ManPagePlan]) -> list[dict[str, typ.Any]]:
    """Stage gzipped copies and return nFPM ``contents`` entries.

    Parameters
    ----------
    plans : list[ManPagePlan]
        Plans returned by :func:`plan_man_pages`.

    Returns
    -------
    list[dict[str, Any]]
        nFPM content entries with ``src``, ``dst`` and ``file_info`` keys.

    Examples
    --------
    >>> stage_man_pages([])
    []
    """
    entries: list[dict[str, typ.Any]] = []
    for plan in plans:
        if plan.source.suffix != ".gz":
            _write_gzip(plan.source, plan.staged)
        entries.append(
            {
                "src": plan.staged.as_posix(),
                "dst": plan.destination,
                "file_info": {"mode": "0644"},
            }
        )
    return entries


__all__ = [
    "ManPagePlan",
    "infer_section",
    "plan_man_pages",
    "planned_gz_path",
    "stage_man_pages",
    "stem_without_section",
]
