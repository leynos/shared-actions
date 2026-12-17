"""Smoke tests for rust-build-release action."""

from __future__ import annotations

import importlib
import importlib.util
import os
import shutil
import sys
import typing as typ
from pathlib import Path

import pytest
from plumbum import local
from syspath_hack import prepend_to_syspath

from cmd_utils_importer import import_cmd_utils
from test_support.plumbum_helpers import run_plumbum_command

if typ.TYPE_CHECKING:
    from types import ModuleType

    from ._packaging_utils import PackagingProject as _PackagingProject
else:  # pragma: no cover - type checking helper
    ModuleType = typ.Any
    _PackagingProject = typ.Any


def _import_packaging_utils() -> ModuleType:
    """Return the packaging utils module, loading it from file as a fallback."""
    try:
        from . import _packaging_utils as pkg_utils
    except ImportError:  # pragma: no cover - fallback for direct invocation
        pkg_utils_path = (
            Path(__file__).resolve().parents[2]
            / "linux-packages"
            / "tests"
            / "_packaging_utils.py"
        )
        spec = importlib.util.spec_from_file_location(
            "linux_packages_packaging_utils", pkg_utils_path
        )
        if spec is None or spec.loader is None:
            msg = "failed to import packaging utils"
            raise ImportError(msg) from None
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        pkg_utils = module
    return pkg_utils


SRC_DIR = Path(__file__).resolve().parents[1] / "src"
prepend_to_syspath(SRC_DIR)

runtime_module = importlib.import_module("runtime")
runtime_available = runtime_module.runtime_available

_packaging_utils = _import_packaging_utils()
BASE_PROJECT = _packaging_utils.packaging_project()

TOOLCHAIN_VERSION = (
    (Path(__file__).resolve().parents[1] / "TOOLCHAIN_VERSION")
    .read_text(encoding="utf-8")
    .strip()
)

WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="requires Windows")
LINUX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="requires Linux")
WINDOWS_KNOWN_FAILURE = pytest.mark.xfail(
    sys.platform == "win32",
    reason=(
        "Known failure on Windows; see "
        "https://github.com/leynos/shared-actions/issues/93"
    ),
    strict=True,
)


HOST_TARGET = runtime_module.DEFAULT_HOST_TARGET


def _has_container_runtime() -> bool:
    """Probe Docker before trying Podman as a fallback.

    ```python
    # When Docker is available, Podman is not probed:
    _has_container_runtime()  # True
    ```
    """
    return runtime_available(
        "docker", cwd=BASE_PROJECT.project_dir
    ) or runtime_available("podman", cwd=BASE_PROJECT.project_dir)


def _supports_linux_cross() -> bool:
    """Require a GNU/Linux host before probing container support.

    ```python
    # For a non-GNU/Linux HOST_TARGET, no runtime probe runs:
    _supports_linux_cross()  # False
    ```
    """
    return HOST_TARGET.endswith("-unknown-linux-gnu") and _has_container_runtime()


def _windows_cross_targets() -> list[str]:
    """List supported Windows targets after probing shared Zig support once.

    ```python
    # With Zig installed, both targets are selected in this order:
    _windows_cross_targets()  # ["x86_64-pc-windows-gnu", "aarch64-pc-windows-gnu"]
    ```
    """
    targets: list[str] = []
    zig_path = shutil.which("zig")
    if shutil.which("x86_64-w64-mingw32-gcc") or zig_path:
        targets.append("x86_64-pc-windows-gnu")
    if shutil.which("aarch64-w64-mingw32-gcc") or zig_path:
        targets.append("aarch64-pc-windows-gnu")
    return targets


def _available_targets() -> list[str]:
    """Query installed build support while retaining host-first target order.

    ```python
    # On a GNU/Linux host with neither Docker nor Podman available:
    _available_targets()  # [HOST_TARGET], with no cross target appended
    ```
    """
    targets = [HOST_TARGET]
    if _supports_linux_cross():
        targets.append("aarch64-unknown-linux-gnu")
    if sys.platform == "win32":
        targets.extend(_windows_cross_targets())
    return targets


_targets = _available_targets()


def _param_for_target(target: str) -> object:
    """Return a parametrization entry for *target* with platform marks."""
    marks: list[pytest.MarkDecorator] = []
    if target != HOST_TARGET and target.endswith("-unknown-linux-gnu"):
        marks.append(LINUX_ONLY)
    if target.endswith(("-pc-windows-gnu", "-pc-windows-msvc")):
        marks.extend((WINDOWS_ONLY, WINDOWS_KNOWN_FAILURE))
    if marks:
        return pytest.param(target, marks=tuple(marks))
    return pytest.param(target)


TARGET_PARAMS = [_param_for_target(target) for target in _targets]


if typ.TYPE_CHECKING:
    from cmd_utils import RunResult
else:
    RunResult = import_cmd_utils().RunResult


def _windows_aarch64_gnu_linker_missing(target: str) -> bool:
    """Return whether this Windows target lacks both supported linkers.

    Examples
    --------
    ```python
    _windows_aarch64_gnu_linker_missing("x86_64-pc-windows-gnu")  # False
    ```
    """
    if sys.platform != "win32":
        return False
    if not target.endswith("-pc-windows-gnu") or "aarch64" not in target:
        return False
    return (
        shutil.which("aarch64-w64-mingw32-gcc") is None and shutil.which("zig") is None
    )


def _cross_build_runtime_missing(target: str, project_dir: Path) -> bool:
    """Return whether a non-Windows cross build lacks Docker and Podman.

    Examples
    --------
    ```python
    _cross_build_runtime_missing(HOST_TARGET, Path("."))  # False
    ```
    """
    if sys.platform == "win32" or target == HOST_TARGET:
        return False
    return not any(
        runtime_available(runtime, cwd=project_dir) for runtime in ("docker", "podman")
    )


def run_script(
    script: Path, *args: str, target_root: Path | None, cwd: Path | None = None
) -> RunResult:
    """Run a build script with a frozen Cargo target root in its child.

    Parameters
    ----------
    script : Path
        Build script to execute.
    *args : str
        Positional arguments forwarded to the script.
    target_root : Path or None
        Target directory selected before the build. ``None`` is an error because
        artifact inspection must use the same root as Cargo.
    cwd : Path or None, optional
        Project directory used as the child's working directory.

    Returns
    -------
    RunResult
        Captured child exit status, output and error text.

    Raises
    ------
    ValueError
        If the fixture did not freeze a target root before invoking the build.

    Examples
    --------
    Pass the project and its already selected root to the runner:

    ``run_script(Path("build.py"), target_root=Path("/build/shared"), cwd=project)``
    """
    if target_root is None:
        message = "integration project target root was not frozen"
        raise ValueError(message)
    python_exe = sys.executable or shutil.which("python") or "python"
    uv_path = shutil.which("uv")
    if uv_path is not None:
        command = local[uv_path]["run", python_exe, str(script)]
    else:
        command = local[python_exe][str(script)]
    if args:
        command = command[list(args)]
    return run_plumbum_command(
        command,
        method="run",
        cwd=cwd,
        env=_packaging_utils._build_child_environment(
            target_root,
            local.env,
            os.environ,
        ),
    )


@pytest.mark.parametrize("target", TARGET_PARAMS)
def test_action_builds_release_binary_and_manpage(
    target: str,
    ensure_toolchain_ready: typ.Callable[[str, str], None],
    packaging_project_paths: _PackagingProject,
) -> None:
    """The build script produces a release binary and man page."""
    script = Path(__file__).resolve().parents[1] / "src" / "main.py"
    project_dir = packaging_project_paths.project_dir
    if shutil.which("rustup") is None:
        pytest.skip("rustup not installed")
    if _windows_aarch64_gnu_linker_missing(target):
        pytest.skip(
            "aarch64 GNU linker not available (need aarch64-w64-mingw32-gcc or zig)"
        )
    if _cross_build_runtime_missing(target, project_dir):
        pytest.skip("container runtime required for cross build")
    ensure_toolchain_ready(TOOLCHAIN_VERSION, HOST_TARGET)
    res = run_script(
        script, target, target_root=packaging_project_paths.target_root, cwd=project_dir
    )
    assert res.returncode == 0, res.stderr
    target_root = packaging_project_paths.target_root
    assert target_root is not None, (
        "the fixture must freeze Cargo's target root before building"
    )
    binary = target_root / (
        f"{target}/release/rust-toy-app" + (".exe" if "windows" in target else "")
    )
    assert binary.exists(), (
        "the release binary must be written under Cargo's selected target root"
    )
    manpage = target_root / f"generated-man/{target}/release/rust-toy-app.1"
    assert manpage.exists(), (
        "the generated man page must be found under the same target root"
    )


def test_fails_without_target(packaging_project_paths: _PackagingProject) -> None:
    """Script exits with an error when no target is provided."""
    script = Path(__file__).resolve().parents[1] / "src" / "main.py"
    project_dir = packaging_project_paths.project_dir
    if shutil.which("rustup") is None:
        pytest.skip("rustup not installed")
    res = run_script(
        script, target_root=packaging_project_paths.target_root, cwd=project_dir
    )
    assert res.returncode != 0, "the action must reject a missing Rust target"
    assert "RBR_TARGET=<unset>" in res.stderr, (
        "the error must identify the unset target input"
    )


def test_fails_for_invalid_toolchain(
    packaging_project_paths: _PackagingProject,
) -> None:
    """Script surfaces rustup errors for invalid toolchains."""
    script = Path(__file__).resolve().parents[1] / "src" / "main.py"
    project_dir = packaging_project_paths.project_dir
    if shutil.which("rustup") is None:
        pytest.skip("rustup not installed")
    res = run_script(
        script,
        HOST_TARGET,
        "--toolchain",
        "bogus",
        target_root=packaging_project_paths.target_root,
        cwd=project_dir,
    )
    assert res.returncode != 0, "the action must reject an uninstalled toolchain"
    assert "requested toolchain 'bogus' not installed" in res.stderr, (
        "the error must identify the unavailable requested toolchain"
    )


def test_fails_for_unsupported_target(
    ensure_toolchain_ready: typ.Callable[[str, str], None],
    packaging_project_paths: _PackagingProject,
) -> None:
    """Script errors when a valid toolchain lacks the requested target."""
    script = Path(__file__).resolve().parents[1] / "src" / "main.py"
    project_dir = packaging_project_paths.project_dir
    if shutil.which("rustup") is None:
        pytest.skip("rustup not installed")
    ensure_toolchain_ready(TOOLCHAIN_VERSION, HOST_TARGET)
    bogus_target = "bogus-target-1234"
    res = run_script(
        script,
        bogus_target,
        "--toolchain",
        TOOLCHAIN_VERSION,
        target_root=packaging_project_paths.target_root,
        cwd=project_dir,
    )
    assert res.returncode != 0, "the action must reject an unsupported target"
    assert f"target '{bogus_target}'" in res.stderr, (
        "the error must identify the unsupported target triple"
    )


def test_accepts_full_toolchain_spec(
    ensure_toolchain_ready: typ.Callable[[str, str], None],
    packaging_project_paths: _PackagingProject,
) -> None:
    """Script accepts fully qualified toolchain triples."""
    script = Path(__file__).resolve().parents[1] / "src" / "main.py"
    project_dir = packaging_project_paths.project_dir
    if shutil.which("rustup") is None:
        pytest.skip("rustup not installed")
    ensure_toolchain_ready(TOOLCHAIN_VERSION, HOST_TARGET)
    full_toolchain = f"{TOOLCHAIN_VERSION}-{HOST_TARGET}"
    res = run_script(
        script,
        HOST_TARGET,
        "--toolchain",
        full_toolchain,
        target_root=packaging_project_paths.target_root,
        cwd=project_dir,
    )
    if res.returncode != 0:
        stdout = res.stdout or ""
        stderr = res.stderr or ""
        print("--- stdout ---", file=sys.stderr)
        print(stdout, file=sys.stderr)
        print("--- stderr ---", file=sys.stderr)
        print(stderr, file=sys.stderr)
    assert res.returncode == 0, (
        f"process exited with {res.returncode}\n"
        f"stdout:\n{res.stdout or ''}\n"
        f"stderr:\n{res.stderr or ''}"
    )


@pytest.mark.parametrize(
    "relative", [False, True], ids=["absolute", "cargo-cwd-relative"]
)
def test_target_root_preserves_inherited_cargo_path(*, relative: bool) -> None:
    """Artifact checks resolve the same environment path as Cargo's cwd."""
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
    """Describe tiny source files without invoking build or package tools."""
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
    """Default Cargo outputs belong to independent fresh scopes and are cleaned."""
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
    """Repeated queries select project/target without changing the source tree."""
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
    """An inherited temporary build route fails before launching a compiler."""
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
    """The packaging resolver fails before compiling with ambiguous drive paths."""
    project = Path(__file__).resolve().parents[4] / "rust-toy-app"
    with pytest.raises(ValueError, match="drive-relative Cargo target is ambiguous"):
        _packaging_utils._effective_target_root(project, target)


@pytest.mark.parametrize("target", ["build", "../build", "D:/build", "/build"])
def test_packaging_ordinary_target_shapes_are_preserved(target: str) -> None:
    """Pure Windows shape validation accepts ordinary relative and absolute roots."""
    _packaging_utils._reject_drive_relative_target(target)


@pytest.mark.parametrize("manager", [None, "/managed/build-limits-rustc"])
@pytest.mark.parametrize("engine", [None, "podman"])
def test_package_build_child_environment_preserves_admission(
    manager: str | None, engine: str | None
) -> None:
    """Preserve parent controls while routing the child target and Podman."""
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
