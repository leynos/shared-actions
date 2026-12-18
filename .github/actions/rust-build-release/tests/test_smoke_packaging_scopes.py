"""Test Cargo target selection and owned packaging scope contracts."""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from _smoke_support import BASE_PROJECT, _packaging_utils

if typ.TYPE_CHECKING:
    from test_support.packaging_targets import PackagingProject as _PackagingProject


@pytest.mark.parametrize(
    "relative", [False, True], ids=["absolute", "cargo-cwd-relative"]
)
def test_target_root_preserves_inherited_cargo_path(*, relative: bool) -> None:
    """Resolve inherited paths from the Cargo project working directory.

    Parameters
    ----------
    relative : bool
        Select a project-relative path when true or an absolute path otherwise.
    """
    project = Path(__file__).resolve().parents[4] / "target" / "fixture-project"
    inherited = "shared-build" if relative else str(project / "absolute-build")
    expected = project / "shared-build" if relative else Path(inherited)
    assert _packaging_utils._effective_target_root(project, inherited) == expected, (
        "relative Cargo targets must resolve from the project directory"
        if relative
        else "absolute Cargo targets must retain their supplied location"
    )


@pytest.fixture
def tiny_packaging_project(tmp_path: Path) -> _PackagingProject:
    """Describe a minimal project without invoking build or package tools.

    Parameters
    ----------
    tmp_path : Path
        Pytest-owned parent for temporary source files.

    Returns
    -------
    PackagingProject
        Temporary Cargo source project path and distinct build and package
        entrypoint paths.
    """
    source = tmp_path / "tiny-project"
    source.mkdir()
    (source / "Cargo.toml").write_text(
        '[package]\nname = "tiny"\nversion = "0.0.0"\n', encoding="utf-8"
    )
    return _packaging_utils.PackagingProject(
        project_dir=source,
        build_script=source / "build.py",
        package_script=source / "package.py",
        polythene_command=BASE_PROJECT.polythene_command,
    )


@pytest.mark.parametrize("inherited", [None, ""], ids=["absent", "empty"])
def test_default_target_roots_use_distinct_owned_scopes(
    tiny_packaging_project: _PackagingProject, inherited: str | None
) -> None:
    """Default Cargo outputs belong to independent fresh scopes and are cleaned.

    Parameters
    ----------
    tiny_packaging_project : PackagingProject
        Minimal borrowed source layout used by both fresh scopes.
    inherited : str or None
        Select no inherited target or an empty value, both of which use the
        default target directory inside each fresh source scope.
    """
    parent = (
        Path(__file__).resolve().parents[4]
        / "target"
        / "pytest-integration"
        / "smoke-scope-unit"
    )
    with (
        _packaging_utils.packaging_project_scope(
            tiny_packaging_project, parent, inherited_target=inherited
        ) as first,
        _packaging_utils.packaging_project_scope(
            tiny_packaging_project, parent, inherited_target=inherited
        ) as second,
    ):
        first_root = _packaging_utils._project_target_root(first)
        second_root = _packaging_utils._project_target_root(second)
        assert first_root != second_root, "each fixture scope must own a unique target"
        for project, root in ((first, first_root), (second, second_root)):
            assert root == project.project_dir / "target", (
                "the fresh project's Cargo output must stay under its source scope"
            )
            assert root.is_relative_to(parent), (
                "owned source and target paths must remain under the worker parent"
            )
            assert not root.resolve().is_relative_to(
                Path("/tmp").resolve(),  # noqa: S108 - rejection-boundary assertion.
            ), "the fixture target must resolve outside /tmp"
            assert not root.exists(), (
                "resolving the default target must not allocate it"
            )
            root.mkdir()
            (root / "build-output").write_text("owned", encoding="utf-8")
    assert not first.project_dir.exists(), (
        "the first owned source scope must be cleaned"
    )
    assert not second.project_dir.exists(), (
        "the second owned source scope must be cleaned"
    )
    assert not first_root.exists(), (
        "the first owned target must be cleaned with its source"
    )
    assert not second_root.exists(), (
        "the second owned target must be cleaned with its source"
    )
    assert tiny_packaging_project.project_dir.is_dir(), (
        "the original project is borrowed"
    )


@pytest.mark.parametrize("inherited", [None, ""], ids=["absent", "empty"])
def test_default_target_resolution_has_no_allocation_side_effect(
    tiny_packaging_project: _PackagingProject, inherited: str | None
) -> None:
    """Repeated queries select project/target without changing the source tree.

    Parameters
    ----------
    tiny_packaging_project : PackagingProject
        Minimal source layout copied into the owned packaging scope.
    inherited : str or None
        Select an absent or empty inherited target, both using the Cargo default.
    """
    parent = (
        Path(__file__).resolve().parents[4]
        / "target"
        / "pytest-integration"
        / "smoke-scope-unit"
    )
    with _packaging_utils.packaging_project_scope(
        tiny_packaging_project, parent, inherited_target=inherited
    ) as project:
        expected = project.project_dir / "target"
        before = sorted(
            path.relative_to(project.project_dir)
            for path in project.project_dir.rglob("*")
        )
        manifest = (project.project_dir / "Cargo.toml").read_bytes()
        first = _packaging_utils._effective_target_root(project.project_dir, inherited)
        second = _packaging_utils._effective_target_root(project.project_dir, inherited)
        assert first == second == expected == project.target_root, (
            "repeated resolution must preserve the frozen target root"
        )
        assert not expected.exists(), "target-root resolution must not allocate output"
        after = sorted(
            path.relative_to(project.project_dir)
            for path in project.project_dir.rglob("*")
        )
        assert after == before, "target-root queries must not alter project contents"
        assert (project.project_dir / "Cargo.toml").read_bytes() == manifest, (
            "target-root resolution must preserve the source manifest"
        )
    assert not project.project_dir.exists(), "the yielded source scope must be cleaned"
    assert tiny_packaging_project.project_dir.is_dir(), (
        "the original project is borrowed"
    )


def test_temporary_target_root_is_rejected() -> None:
    """Reject a temporary target root before launching a compiler.

    The test supplies a fixed negative path and never allocates it.
    """
    project = Path(__file__).resolve().parents[4] / "rust-toy-app"
    with pytest.raises(
        ValueError, match="integration Cargo target must be outside /tmp"
    ):
        _packaging_utils._validate_target_root(
            _packaging_utils._effective_target_root(
                project,
                "/tmp/forbidden-cargo-target",  # noqa: S108 - negative input; never allocated.
            )
        )


@pytest.mark.parametrize("target", ["D:build", "C:", "z:relative/path"])
def test_packaging_drive_relative_target_is_rejected(target: str) -> None:
    """Reject Windows drive-relative target shapes before compiling.

    Parameters
    ----------
    target : str
        Ambiguous drive-relative path selected from the negative-case table.
    """
    project = Path(__file__).resolve().parents[4] / "rust-toy-app"
    with pytest.raises(ValueError, match="drive-relative Cargo target is ambiguous"):
        _packaging_utils._effective_target_root(project, target)


@pytest.mark.parametrize("target", ["build", "../build", "D:/build", "/build"])
def test_packaging_ordinary_target_shapes_are_preserved(target: str) -> None:
    """Accept ordinary path shapes on every host operating system.

    Parameters
    ----------
    target : str
        Relative or absolute shape selected from the valid-case table.
    """
    _packaging_utils._reject_drive_relative_target(target)


@pytest.mark.parametrize("manager", [None, "/managed/build-limits-rustc"])
@pytest.mark.parametrize("engine", [None, "podman"])
def test_package_build_child_environment_preserves_admission(
    manager: str | None, engine: str | None
) -> None:
    """Preserve parent controls while routing target and container settings.

    Parameters
    ----------
    manager : str or None
        Select absent or installed compiler admission wrapper.
    engine : str or None
        Select inherited container engine or explicit Podman override.
    """
    inherited = {
        "RUSTDOC": "/managed/build-limits-rustdoc",
        "CARGO_HOME": "/shared/cargo",
        "RUSTC_WORKSPACE_WRAPPER": "/managed/workspace-wrapper",
        "CARGO_TARGET_DIR": "old-target",
        "CROSS_CONTAINER_ENGINE": "docker",
    }
    if manager is not None:
        inherited["RUSTC_WRAPPER"] = manager
    plumbum_environment = {"PLUMBUM_ONLY": "retained", "RUSTDOC": "stale-plumbum-value"}
    before_plumbum = plumbum_environment.copy()
    before = inherited.copy()
    target_root = Path(__file__).resolve().parents[4] / "target" / "contract-only"
    child = _packaging_utils._build_child_environment(
        target_root,
        plumbum_environment,
        inherited,
        container_engine=engine,
    )
    assert child == {
        **before_plumbum,
        **before,
        "CARGO_TARGET_DIR": str(target_root),
        "CROSS_CONTAINER_ENGINE": "podman" if engine is not None else "docker",
    }, "the child must receive the frozen target and selected container engine"
    assert inherited == before, (
        "constructing a child environment must preserve process values"
    )
    assert plumbum_environment == before_plumbum, (
        "constructing a child must preserve caller values"
    )
