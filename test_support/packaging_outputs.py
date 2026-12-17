"""Package output normalization, cleanup and discovery."""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from test_support.packaging_records import (
        BuildArtefacts,
        PackagingConfig,
        PackagingProject,
    )


class _PackageMatcher(typ.Protocol):
    """Find one package artefact from the candidate paths supplied by its caller."""

    def __call__(self, paths: cabc.Iterable[Path], *, description: str) -> Path:
        """Return the unique path or propagate the caller's artefact error."""
        ...


def _project_target_root(project: PackagingProject) -> Path:
    """Return the frozen target or reject a project that has not been cloned."""
    if project.target_root is None:
        message = "build fixtures must be cloned before resolving their target root"
        raise ValueError(message)
    return project.target_root


def _built_binary_path(
    project: PackagingProject,
    build: BuildArtefacts,
    config: PackagingConfig,
) -> Path:
    """Locate the executable under the same frozen root used by build and package."""
    return _project_target_root(project) / build.target / "release" / config.bin_name


def _normalized_package_formats(formats: typ.Iterable[str]) -> list[str]:
    """Normalize and deduplicate nonblank package formats in their original order."""
    ordered_formats: list[str] = []
    for entry in formats:
        trimmed = entry.strip().lower()
        if not trimmed:
            continue
        if trimmed not in ordered_formats:
            ordered_formats.append(trimmed)
    return ordered_formats


def _remove_previous_packages(project_dir: Path, config: PackagingConfig) -> None:
    """Remove earlier package outputs before checking the new invocation's results."""
    dist_dir = project_dir / "dist"
    if not dist_dir.exists():
        return
    for pattern in (f"{config.name}_*.deb", f"{config.name}-*.rpm"):
        for existing in dist_dir.glob(pattern):
            existing.unlink()


def _packaged_outputs(
    project_dir: Path,
    config: PackagingConfig,
    formats: typ.Iterable[str],
    *,
    matcher: _PackageMatcher,
) -> dict[str, Path]:
    """Find exactly one generated package for each recognized requested format."""
    results: dict[str, Path] = {}
    for fmt in formats:
        if fmt == "deb":
            pattern = f"dist/{config.name}_{config.version}-{config.release}_*.deb"
        elif fmt == "rpm":
            pattern = f"dist/{config.name}-{config.version}-{config.release}*.rpm"
        else:
            continue
        results[fmt] = matcher(
            project_dir.glob(pattern),
            description=f"{config.name} {fmt} package",
        )
    return results
