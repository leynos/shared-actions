"""Metadata, paths and owned filesystem scopes for packaging integration."""

from __future__ import annotations

import contextlib
import dataclasses as dc
import os
import shutil
import tempfile
import typing as typ
from pathlib import Path

from test_support.packaging_paths import (
    _effective_target_root,
    _validate_owned_parent,
    _validate_target_root,
)
from test_support.packaging_paths import (
    _reject_drive_relative_target as _reject_drive_relative_target,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class _PackageMatcher(typ.Protocol):
    """Find one package artifact from the candidate paths supplied by its caller."""

    def __call__(self, paths: cabc.Iterable[Path], *, description: str) -> Path:
        """Return the unique path or propagate the caller's artifact error."""
        ...


@dc.dataclass(frozen=True, slots=True)
class PackagingConfig:
    """Static package metadata shared by packaging test consumers.

    Attributes
    ----------
    name : str
        Cargo package and package-file stem.
    bin_name : str
        Executable installed into the package.
    version : str
        Upstream package version.
    release : str
        Distribution package release number.
    """

    name: str
    bin_name: str
    version: str
    release: str


Command = tuple[str, ...]


@dc.dataclass(frozen=True, slots=True)
class PackagingProject:
    """Source and entrypoint paths shared by build and package consumers.

    Attributes
    ----------
    project_dir : Path
        Source tree used as the child working directory.
    build_script : Path
        Entrypoint that builds the project under ``target_root``.
    package_script : Path
        Entrypoint that packages the binary under ``target_root``.
    polythene_command : Command
        Executable and fixed options for isolated packaging commands.
    target_root : Path or None
        Frozen validated Cargo output root. Original project descriptions leave
        it unset; ``clone_packaging_project`` assigns it to the owned clone.
    """

    project_dir: Path
    build_script: Path
    package_script: Path
    polythene_command: Command
    target_root: Path | None = None


@dc.dataclass(frozen=True, slots=True)
class BuildArtefacts:
    """Build outputs passed from the build consumer to package consumers.

    Attributes
    ----------
    target : str
        Rust target triple used to build the executable.
    man_page : Path
        Path discovered under the target root. This record does not own or
        extend the file's lifetime: callers must keep its filesystem owner and
        any enclosing source scope alive while consuming the path.
    """

    target: str
    man_page: Path


DEFAULT_TARGET: typ.Final[str] = "x86_64-unknown-linux-gnu"


DEFAULT_CONFIG: typ.Final[PackagingConfig] = PackagingConfig(
    name="rust-toy-app",
    bin_name="rust-toy-app",
    version="0.1.0",
    release="1",
)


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


def clone_packaging_project(
    clone_root: Path, project: PackagingProject, *, inherited_target: str | None
) -> PackagingProject:
    """Clone source files and freeze the explicitly selected Cargo target.

    Parameters
    ----------
    clone_root : Path
        Owned directory that receives a copy of the source project.
    project : PackagingProject
        Original source layout and build/package entrypoints.
    inherited_target : str or None
        Required explicit override. Relative values follow the cloned Cargo
        project's directory. Empty and absent values select its target child.

    Returns
    -------
    PackagingProject
        Cloned sources with one validated, frozen target root for all consumers.

    Raises
    ------
    ValueError
        The selected target is drive-relative or resolves under /tmp.
    OSError
        Source copying or removal of stale clone-local outputs fails.

    Notes
    -----
    The caller owns clone_root until every build/package child has finished.
    Existing target and dist children of the fresh clone are removed. A target
    outside that owned scope is borrowed and can be retained safely afterwards.
    Validation resolves symlinks without allocating the selected target.

    Examples
    --------
    Using inherited_target="/cache/shared" freezes /cache/shared even when the
    new clone is under /repo/owned/project. Removing the owned clone leaves
    that borrowed cache available for subsequent callers.
    """
    destination = clone_root / project.project_dir.name
    shutil.copytree(
        project.project_dir,
        destination,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(".cache", ".uv-cache"),
    )
    for leftover in ("target", "dist"):
        stale_path = destination / leftover
        if not stale_path.exists():
            continue
        if stale_path.is_dir():
            shutil.rmtree(stale_path)
        else:
            stale_path.unlink()
    target_root = _effective_target_root(destination, inherited_target)
    _validate_target_root(target_root)
    return dc.replace(project, project_dir=destination, target_root=target_root)


@contextlib.contextmanager
def packaging_project_scope(
    project: PackagingProject,
    owned_parent: Path,
    *,
    inherited_target: str | None,
) -> cabc.Iterator[PackagingProject]:
    """Own fresh repository sources until every yielded build/package child exits.

    Parameters
    ----------
    project : PackagingProject
        Original source paths and build/package entrypoints to clone.
    owned_parent : Path
        Repository-owned allocation parent that must resolve outside /tmp and
        outside ``project.project_dir``. Relative parents are anchored to the
        project; sibling paths such as ``../build-scopes`` are valid.
    inherited_target : str or None
        Explicit target override captured by the fixture composition root.
        Relative values use the cloned Cargo project's working directory.

    Yields
    ------
    PackagingProject
        Fresh sources with one frozen target for build and artefact consumers.

    Notes
    -----
    Only the unique directory allocated here is cleaned. Inherited targets
    escaping it are borrowed. The caller must finish yielded build/package
    children before leaving this scope; it never changes the parent environment.

    Examples
    --------
    ```python
    with packaging_project_scope(
        base, owned_parent, inherited_target="../build"
    ) as clone:
        # clone.target_root is clone.project_dir / ".." / "build".
        # Complete all child commands before leaving this source scope.
        pass
    ```
    """
    validated_parent = _validate_owned_parent(project.project_dir, owned_parent)
    validated_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="packaging-source-", dir=validated_parent
    ) as owned:
        yield clone_packaging_project(
            Path(owned), project, inherited_target=inherited_target
        )


def _resolve_man_page(
    target_root: Path,
    target: str,
    config: PackagingConfig,
) -> Path:
    """Locate the man page for *config.bin_name*.

    Prefers the stable ``target/generated-man/<target>/release/<bin>.1`` path.
    Falls back to the legacy Cargo build-output glob when the stable path is
    absent.  Raises ``FileNotFoundError`` when no match is found and
    ``RuntimeError`` when multiple legacy matches are found.
    """
    stable = target_root / f"generated-man/{target}/release/{config.bin_name}.1"
    if stable.exists():
        return stable
    matches = list(
        target_root.glob(
            f"{target}/release/build/{config.name}-*/out/{config.bin_name}.1"
        )
    )
    if len(matches) == 0:
        message = (
            f"{config.name} man page not found at {stable} "
            f"or under target/{target}/release/build/*/out/"
        )
        raise FileNotFoundError(message)
    if len(matches) > 1:
        paths = "\n  ".join(str(match) for match in matches)
        message = (
            f"expected exactly one legacy man page for {config.name}, "
            f"found {len(matches)}:\n  {paths}"
        )
        raise RuntimeError(message)
    return matches[0]


@contextlib.contextmanager
def _toolchain_install_lock() -> typ.Iterator[None]:
    """Serialise rustup toolchain use across xdist workers.

    Concurrent ``rustup toolchain install`` runs of one toolchain race on the
    shared ``~/.rustup`` directory ("Directory not empty"), so workers take an
    exclusive file lock; where ``fcntl`` is unavailable the lock is a no-op.
    """
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows
        yield
        return
    # One lock per user: a shared temporary directory may hold another user's
    # file, which this process could not open.
    lock_path = (
        Path(tempfile.gettempdir())
        / f"shared-actions-rustup-install-{os.getuid()}.lock"
    )
    with lock_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _build_child_environment(
    target_root: Path,
    plumbum_environment: cabc.Mapping[str, str],
    process_environment: cabc.Mapping[str, str],
    *,
    container_engine: str | None = None,
) -> dict[str, str]:
    """Merge captured controls and apply explicit child target and engine overrides."""
    effective = {
        **{key: str(value) for key, value in plumbum_environment.items()},
        **{key: str(value) for key, value in process_environment.items()},
        "CARGO_TARGET_DIR": str(target_root),
    }
    if container_engine is not None:
        effective["CROSS_CONTAINER_ENGINE"] = container_engine
    return effective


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


def _packaging_project(test_file: Path, polythene_command: Command) -> PackagingProject:
    """Return the filesystem layout for the packaging fixtures."""
    tests_root = test_file.parents[1]
    project_dir = test_file.parents[4] / "rust-toy-app"
    actions_root = tests_root.parent
    return PackagingProject(
        project_dir=project_dir,
        build_script=actions_root / "rust-build-release" / "src" / "main.py",
        package_script=tests_root / "scripts" / "package.py",
        polythene_command=polythene_command,
    )


__all__ = [
    "DEFAULT_CONFIG",
    "DEFAULT_TARGET",
    "BuildArtefacts",
    "PackagingConfig",
    "PackagingProject",
    "clone_packaging_project",
    "packaging_project_scope",
]
