"""Verify copy, output removal and scoped ownership from packaging_lifecycle."""

from __future__ import annotations

import tempfile
from pathlib import Path

from test_support.packaging_lifecycle import (
    _remove_cloned_outputs,
    clone_packaging_project,
    packaging_project_scope,
)
from test_support.packaging_records import PackagingProject


def _project_with_outputs(source_parent: Path) -> PackagingProject:
    """Create a source project with stale Cargo and distribution outputs."""
    source = source_parent / "rust-toy-app"
    (source / "target").mkdir(parents=True)
    (source / "target" / "stale-build.txt").write_text(
        "source target", encoding="utf-8"
    )
    (source / "dist").mkdir()
    (source / "dist" / "stale-package.txt").write_text("source dist", encoding="utf-8")
    return PackagingProject(
        project_dir=source,
        build_script=source / "build.py",
        package_script=source / "package.py",
        polythene_command=("polythene",),
    )


def _temporary_repository_directory() -> tempfile.TemporaryDirectory[str]:
    """Allocate test-owned build storage under the repository target tree."""
    target_directory = Path(__file__).resolve().parents[1] / "target"
    target_directory.mkdir(exist_ok=True)
    return tempfile.TemporaryDirectory(dir=target_directory)


def test_clone_preserves_copied_outputs_until_explicit_removal(
    tmp_path: Path,
) -> None:
    """Keep the clone operation limited to copying and target selection.

    Parameters
    ----------
    tmp_path : Path
        Temporary source root holding the stale output fixtures.
    """
    project = _project_with_outputs(tmp_path)
    with _temporary_repository_directory() as raw_clone_root:
        borrowed_target = Path(raw_clone_root) / "borrowed-target"
        borrowed_target.mkdir()
        clone_root = Path(raw_clone_root) / "sources"
        cloned = clone_packaging_project(
            clone_root,
            project,
            inherited_target=str(borrowed_target),
        )

        assert (cloned.project_dir / "target" / "stale-build.txt").is_file(), (
            "Cloning must retain copied Cargo output until the caller removes it"
        )
        assert (cloned.project_dir / "dist" / "stale-package.txt").is_file(), (
            "Cloning must retain copied distribution output until explicit removal"
        )
        assert cloned.target_root == borrowed_target, (
            "Cloning must freeze the explicitly borrowed target root"
        )


def test_remove_cloned_outputs_preserves_source_and_borrowed_target(
    tmp_path: Path,
) -> None:
    """Delete only copied outputs owned by the cloned source tree.

    Parameters
    ----------
    tmp_path : Path
        Temporary source root holding outputs that cleanup must preserve.
    """
    project = _project_with_outputs(tmp_path)
    with _temporary_repository_directory() as raw_clone_root:
        clone_root = Path(raw_clone_root)
        borrowed_target = clone_root / "borrowed-target"
        borrowed_target.mkdir()
        borrowed_marker = borrowed_target / "keep.txt"
        borrowed_marker.write_text("borrowed output", encoding="utf-8")
        cloned = clone_packaging_project(
            clone_root / "sources",
            project,
            inherited_target=str(borrowed_target),
        )

        _remove_cloned_outputs(cloned)

        assert not (cloned.project_dir / "target").exists(), (
            "Explicit cleanup must remove the cloned target directory"
        )
        assert not (cloned.project_dir / "dist").exists(), (
            "Explicit cleanup must remove the cloned dist directory"
        )
        assert (project.project_dir / "target" / "stale-build.txt").is_file(), (
            "Cleanup must not remove target output from the source project"
        )
        assert (project.project_dir / "dist" / "stale-package.txt").is_file(), (
            "Cleanup must not remove distribution output from the source project"
        )
        assert borrowed_marker.read_text(encoding="utf-8") == "borrowed output", (
            "Cleanup must preserve the target borrowed outside the clone"
        )


def test_project_scope_removes_copied_outputs_and_cleans_owned_clone(
    tmp_path: Path,
) -> None:
    """Yield a clean clone and remove its owned source tree on scope exit.

    Parameters
    ----------
    tmp_path : Path
        Temporary source root whose stale outputs are copied into the scope.
    """
    project = _project_with_outputs(tmp_path)
    with _temporary_repository_directory() as raw_parent:
        owned_parent = Path(raw_parent)
        borrowed_target = owned_parent / "borrowed-target"
        borrowed_target.mkdir()

        with packaging_project_scope(
            project,
            owned_parent,
            inherited_target=str(borrowed_target),
        ) as cloned:
            clone_directory = cloned.project_dir
            assert not (clone_directory / "target").exists(), (
                "The source scope must remove copied target output before yielding"
            )
            assert not (clone_directory / "dist").exists(), (
                "The source scope must remove copied dist output before yielding"
            )
            assert cloned.target_root == borrowed_target, (
                "The source scope must retain the explicitly borrowed target root"
            )

        assert not clone_directory.exists(), (
            "Scope exit must clean the source clone it allocated"
        )
        assert borrowed_target.is_dir(), (
            "Scope cleanup must preserve the borrowed target directory"
        )
