"""Owned packaging source scopes and build child inputs."""

from __future__ import annotations

import contextlib
import dataclasses as dc
import shutil
import sys
import tempfile
import time
import typing as typ
from pathlib import Path

from test_support.packaging_paths import (
    _effective_target_root,
    _validate_owned_parent,
    _validate_target_root,
)
from test_support.packaging_records import PackagingProject

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from test_support.packaging_records import Command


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
        Copying source files or validating the selected target fails.

    Notes
    -----
    The caller owns clone_root until every build/package child has finished.
    Existing target and dist children are copied unchanged. A target outside
    that owned scope is borrowed and can be retained safely afterwards.
    Validation resolves symlinks without allocating the selected target.

    Examples
    --------
    Using inherited_target="/cache/shared" freezes /cache/shared even when the
    new clone is under /repo/owned/project. The copied source outputs remain
    available until the caller explicitly removes them.
    """
    destination = clone_root / project.project_dir.name
    shutil.copytree(
        project.project_dir,
        destination,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(".cache", ".uv-cache"),
    )
    target_root = _effective_target_root(destination, inherited_target)
    _validate_target_root(target_root)
    return dc.replace(project, project_dir=destination, target_root=target_root)


def _remove_cloned_outputs(project: PackagingProject) -> None:
    """Remove copied target and dist outputs from the cloned project only."""
    for leftover in ("target", "dist"):
        stale_path = project.project_dir / leftover
        if not stale_path.exists():
            continue
        if stale_path.is_dir():
            shutil.rmtree(stale_path)
        else:
            stale_path.unlink()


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
    temporary = tempfile.TemporaryDirectory(
        prefix="packaging-source-", dir=validated_parent
    )
    owned = Path(temporary.name)
    try:
        cloned = clone_packaging_project(
            owned, project, inherited_target=inherited_target
        )
        _remove_cloned_outputs(cloned)
        yield cloned
    finally:
        _cleanup_owned_source(temporary.cleanup)


def _cleanup_owned_source(
    cleanup: cabc.Callable[[], None],
    *,
    platform: str = sys.platform,
    pause: cabc.Callable[[float], None] = time.sleep,
) -> None:
    """Retry only transient Windows sharing violations for owned source cleanup."""
    attempts = 5
    for attempt in range(attempts):
        try:
            cleanup()
        except OSError as error:
            is_sharing_violation = getattr(error, "winerror", None) == 32
            retryable = platform == "win32" and is_sharing_violation
            if not retryable or attempt + 1 == attempts:
                raise
            pause(0.05)
        else:
            break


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


def _packaging_project(
    test_file: Path,
    polythene_command: Command,
    *,
    nfpm_version_provider: cabc.Callable[[], str] | None = None,
) -> PackagingProject:
    """Return fixture paths with the explicitly supplied lazy release provider."""
    tests_root = test_file.parents[1]
    project_dir = test_file.parents[4] / "rust-toy-app"
    actions_root = tests_root.parent
    return PackagingProject(
        project_dir=project_dir,
        build_script=actions_root / "rust-build-release" / "src" / "main.py",
        package_script=tests_root / "scripts" / "package.py",
        polythene_command=polythene_command,
        nfpm_version_provider=nfpm_version_provider,
    )


__all__ = ["clone_packaging_project", "packaging_project_scope"]
