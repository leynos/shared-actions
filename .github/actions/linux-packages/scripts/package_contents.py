"""Plan and stage the nFPM contents for a Linux package.

Planning resolves and validates inputs, checks collisions and returns a
``PackageContentsPlan`` without writing. Staging is a command: it writes the
planned man-page gzip files and returns the nFPM entries.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path  # noqa: TC003 - doctest examples construct Paths

try:
    from .additional_files import (
        AdditionalFile,
        build_additional_entries,
    )
    from .man_pages import ManPagePlan, plan_man_pages, stage_man_pages
    from .packaging_errors import PackagingError
except ImportError:  # pragma: no cover - fallback for direct execution
    from additional_files import AdditionalFile, build_additional_entries
    from man_pages import ManPagePlan, plan_man_pages, stage_man_pages
    from packaging_errors import PackagingError


def _matches_planned_output(source: Path, output: Path) -> bool:
    """Return whether *source* aliases *output* by path or inode."""
    try:
        return source.resolve() == output.resolve() or (
            output.exists() and source.samefile(output)
        )
    except OSError as exc:
        raise PackagingError.path_inspection_failed(source) from exc


def _reject_man_stage_collisions(
    plans: list[ManPagePlan], additional_sources: list[Path]
) -> None:
    """Raise when man staging would overwrite an additional source."""
    planned_outputs = [plan.staged for plan in plans if plan.source.suffix != ".gz"]
    for source in additional_sources:
        if any(_matches_planned_output(source, output) for output in planned_outputs):
            raise PackagingError.man_stage_collision(source)


class PackageContentsSpec(typ.NamedTuple):
    """Inputs required to plan the nFPM package contents.

    Attributes
    ----------
    bin_path : Path
        Built binary installed as ``/usr/bin/<bin_name>``.
    bin_name : str
        Installed binary name.
    package_name : str
        Package identifier used for the licence destination.
    licence_path : Path | None
        Licence file to install, or ``None`` when the caller has none.
    man_sources : list[Path]
        Man page sources to gzip and install.
    man_section : str
        Section used when a man page name has no numeric suffix.
    man_stage : Path
        Directory used to stage gzipped man pages.
    additional_files : list[AdditionalFile]
        Resolved ``source|destination`` mappings supplied by the caller.

    Examples
    --------
    >>> spec = PackageContentsSpec(
    ...     bin_path=Path("target/release/toy"),
    ...     bin_name="toy",
    ...     package_name="toy",
    ...     licence_path=None,
    ...     man_sources=[],
    ...     man_section="1",
    ...     man_stage=Path("dist/.man"),
    ...     additional_files=[],
    ... )
    >>> spec.bin_name
    'toy'
    """

    bin_path: Path
    bin_name: str
    package_name: str
    licence_path: Path | None
    man_sources: list[Path]
    man_section: str
    man_stage: Path
    additional_files: list[AdditionalFile]


class PackageContentsPlan(typ.NamedTuple):
    """Planned nFPM entries and man pages awaiting staging.

    Attributes
    ----------
    base_entries : list[dict[str, Any]]
        Binary and licence entries, ready for nFPM.
    additional_entries : list[dict[str, Any]]
        Caller-supplied file entries, ready for nFPM.
    man_pages : list[ManPagePlan]
        Man pages whose gzipped copies staging writes.
    """

    base_entries: list[dict[str, typ.Any]]
    additional_entries: list[dict[str, typ.Any]]
    man_pages: list[ManPagePlan]


def plan_package_contents(spec: PackageContentsSpec) -> PackageContentsPlan:
    """Return the planned package contents without writing any files.

    The binary and optional licence are planned first, followed by man pages
    and caller-supplied additional files. Man-page sources must exist, and
    additional sources must already be resolved by
    :func:`additional_files.resolve_additional_sources`. Additional
    destinations are checked against every destination already assigned.

    Parameters
    ----------
    spec : PackageContentsSpec
        Paths and resolved caller mappings that describe the package payload.

    Returns
    -------
    PackageContentsPlan
        Base entries, additional entries and man pages to stage.

    Raises
    ------
    PackagingError
        If a man page is missing, an additional destination conflicts with an
        assigned path, or a staged man page would overwrite an additional
        source.

    Examples
    --------
    >>> plan = plan_package_contents(
    ...     PackageContentsSpec(
    ...         bin_path=Path("target/release/toy"),
    ...         bin_name="toy",
    ...         package_name="toy",
    ...         licence_path=None,
    ...         man_sources=[],
    ...         man_section="1",
    ...         man_stage=Path("dist/.man"),
    ...         additional_files=[],
    ...     )
    ... )
    >>> plan.base_entries[0]["dst"]
    '/usr/bin/toy'
    """
    base_entries: list[dict[str, typ.Any]] = [
        {
            "src": spec.bin_path.as_posix(),
            "dst": f"/usr/bin/{spec.bin_name}",
            "file_info": {"mode": "0755"},
        }
    ]
    if spec.licence_path is not None:
        base_entries.append(
            {
                "src": spec.licence_path.as_posix(),
                "dst": f"/usr/share/doc/{spec.package_name}/copyright",
                "file_info": {"mode": "0644"},
            }
        )

    man_pages = plan_man_pages(spec.man_sources, spec.man_section, spec.man_stage)
    _reject_man_stage_collisions(
        man_pages, [item.source for item in spec.additional_files]
    )
    reserved_destinations = [str(entry["dst"]) for entry in base_entries] + [
        plan.destination for plan in man_pages
    ]
    additional_entries = build_additional_entries(
        spec.additional_files, reserved_destinations=reserved_destinations
    )
    return PackageContentsPlan(
        base_entries=base_entries,
        additional_entries=additional_entries,
        man_pages=man_pages,
    )


def stage_package_contents(plan: PackageContentsPlan) -> list[dict[str, typ.Any]]:
    """Stage planned man pages and return every nFPM ``contents`` entry.

    Parameters
    ----------
    plan : PackageContentsPlan
        Plan returned by :func:`plan_package_contents`.

    Returns
    -------
    list[dict[str, Any]]
        nFPM content entries with ``src``, ``dst`` and ``file_info`` keys.

    Examples
    --------
    >>> plan = PackageContentsPlan(
    ...     base_entries=[],
    ...     additional_entries=[],
    ...     man_pages=[],
    ... )
    >>> stage_package_contents(plan)
    []
    """
    return [
        *plan.base_entries,
        *stage_man_pages(plan.man_pages),
        *plan.additional_entries,
    ]


__all__ = [
    "PackageContentsPlan",
    "PackageContentsSpec",
    "plan_package_contents",
    "stage_package_contents",
]
