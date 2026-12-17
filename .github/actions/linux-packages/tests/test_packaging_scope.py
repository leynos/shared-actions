"""Check packaging source and target ownership through success and failure scopes.

All filesystem contracts use tiny source fixtures and require no compiler or
packaging child. Borrowed outputs remain available until their owner's scope ends.
"""

from __future__ import annotations

from pathlib import Path

import _packaging_utils as pkg_utils
import pytest

REPOSITORY = Path(__file__).resolve().parents[4]


@pytest.fixture
def source_project(tmp_path: Path) -> pkg_utils.PackagingProject:
    """Describe tiny source files for allocation and cleanup unit contracts.

    Parameters
    ----------
    tmp_path : Path
        Temporary directory receiving the original source project.

    Returns
    -------
    PackagingProject
        Temporary source path and separate build/package entrypoint paths.
        The scripts are described but never executed and target_root is unset.
    """
    source = tmp_path / "sample"
    source.mkdir()
    (source / "Cargo.toml").write_text('[package]\nname = "sample"\n', encoding="utf-8")
    return pkg_utils.PackagingProject(
        project_dir=source,
        build_script=source / "build.py",
        package_script=source / "package.py",
        polythene_command=pkg_utils.DEFAULT_POLYTHENE_COMMAND,
    )


def test_packaging_scope_owns_sources_and_project_relative_outputs(
    source_project: pkg_utils.PackagingProject,
) -> None:
    """Relative targets stay with the clone and only that fresh scope is removed.

    Parameters
    ----------
    source_project : PackagingProject
        Original temporary source metadata, retained after clone cleanup.
    """
    parent = REPOSITORY / "target" / "pytest-integration" / "lifecycle-unit"
    with pkg_utils.packaging_project_scope(
        source_project, parent, inherited_target="../relative-target"
    ) as cloned:
        root = pkg_utils._project_target_root(cloned)
        assert root == cloned.project_dir / ".." / "relative-target", (
            "Relative output must follow cloned Cargo cwd"
        )
        assert not root.resolve().is_relative_to(Path("/") / "tmp"), (
            "Owned build output must remain outside /tmp"
        )
        root.mkdir()
        marker = root / "build-output"
        marker.write_text("owned", encoding="utf-8")
        assert (cloned.project_dir / "Cargo.toml").is_file(), (
            "The owned clone must retain source files"
        )
    assert not cloned.project_dir.exists(), "Scope exit must remove owned clone sources"
    assert not marker.exists(), "Scope exit must remove owned build outputs"
    assert source_project.project_dir.is_dir(), (
        "Scope exit must retain the borrowed source"
    )


def _simulate_failed_borrowed_build(actual: Path, expected: Path) -> None:
    """Check the borrowed target before simulating a build failure inside its scope."""
    assert actual.resolve() == expected.resolve(), (
        "Failure must occur with the borrowed target"
    )
    message = "simulated build failure"
    raise RuntimeError(message)


@pytest.mark.parametrize(
    "relative", [False, True], ids=["absolute", "escaping-relative"]
)
def test_packaging_scope_keeps_borrowed_external_target_on_failure(
    source_project: pkg_utils.PackagingProject, *, relative: bool
) -> None:
    """Failure cleanup removes fresh sources while borrowed target outputs survive.

    Parameters
    ----------
    source_project : PackagingProject
        Original source project cloned independently for each owned scope.
    relative : bool
        Whether to select the sibling target through a parent-relative path
        instead of its absolute path.
    """
    parent = REPOSITORY / "target" / "pytest-integration" / "lifecycle-unit"
    with pkg_utils.packaging_project_scope(
        source_project, parent, inherited_target=None
    ) as sibling:
        borrowed = pkg_utils._project_target_root(sibling)
        borrowed.mkdir()
        marker = borrowed / "keep-output"
        marker.write_text("borrowed", encoding="utf-8")
        placeholder = parent / "future-owned-scope" / source_project.project_dir.name
        inherited = (
            str(borrowed.relative_to(placeholder, walk_up=True))
            if relative
            else str(borrowed)
        )
        with (
            pytest.raises(RuntimeError, match="simulated build failure"),
            pkg_utils.packaging_project_scope(
                source_project, parent, inherited_target=inherited
            ) as cloned,
        ):
            _simulate_failed_borrowed_build(
                pkg_utils._project_target_root(cloned), borrowed
            )
        assert not cloned.project_dir.exists(), "Failure unwind must remove fresh clone"
        assert marker.read_text(encoding="utf-8") == "borrowed", (
            "Failure unwind must retain borrowed output"
        )


def test_packaging_scope_anchors_relative_parent_to_project(
    source_project: pkg_utils.PackagingProject,
) -> None:
    """Relative allocation uses the validated project path without changing cwd.

    Parameters
    ----------
    source_project : PackagingProject
        Original source metadata for the outer and inner clone lifetimes.
    """
    cwd = Path.cwd()
    parent = REPOSITORY / "target" / "pytest-integration" / "lifecycle-unit"
    with pkg_utils.packaging_project_scope(
        source_project, parent, inherited_target=None
    ) as owner:
        relative_parent = Path("..") / (
            "relative-parent-" + owner.project_dir.parent.name
        )
        expected_parent = owner.project_dir / relative_parent
        assert expected_parent.resolve() != (cwd / relative_parent).resolve(), (
            "Project-relative parent must differ from process cwd"
        )
        with pkg_utils.packaging_project_scope(
            owner, relative_parent, inherited_target=None
        ) as cloned:
            assert (
                cloned.project_dir.parent.parent.resolve() == expected_parent.resolve()
            ), "Allocation must use its validated project parent"
            assert (cloned.project_dir / "Cargo.toml").is_file(), (
                "The nested clone must retain source files"
            )
            assert (
                pkg_utils._project_target_root(cloned) == cloned.project_dir / "target"
            ), "Default output must be clone/target"
        assert not cloned.project_dir.exists(), (
            "Inner scope exit must remove nested clone"
        )
        assert (owner.project_dir / "Cargo.toml").is_file(), (
            "Inner cleanup must retain outer-owned source"
        )
    assert not expected_parent.exists(), (
        "Outer cleanup must remove its nested allocation"
    )
    assert Path.cwd() == cwd, "Allocation must preserve process cwd"
