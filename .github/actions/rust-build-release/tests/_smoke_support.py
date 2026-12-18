"""Share host-aware target discovery and child runners across smoke tests."""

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

from test_support.plumbum_helpers import run_plumbum_command

if typ.TYPE_CHECKING:
    from types import ModuleType

    from _pytest.mark.structures import ParameterSet

    from cmd_utils import RunResult

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
prepend_to_syspath(SRC_DIR)
runtime_module = importlib.import_module("runtime")
runtime_available = runtime_module.runtime_available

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
    zig_path = shutil.which("zig")
    candidates = (
        (shutil.which("x86_64-w64-mingw32-gcc"), "x86_64-pc-windows-gnu"),
        (shutil.which("aarch64-w64-mingw32-gcc"), "aarch64-pc-windows-gnu"),
    )
    return [target for linker, target in candidates if linker or zig_path]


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


def _param_for_target(target: str) -> ParameterSet:
    """Return a parametrization entry for *target* with platform marks."""
    marks: list[pytest.MarkDecorator] = []
    if target != HOST_TARGET and target.endswith("-unknown-linux-gnu"):
        marks.append(LINUX_ONLY)
    if target.endswith(("-pc-windows-gnu", "-pc-windows-msvc")):
        marks.extend((WINDOWS_ONLY, WINDOWS_KNOWN_FAILURE))
    return pytest.param(target, marks=tuple(marks))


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


def _requires_container_runtime(target: str) -> bool:
    """Classify the cross builds that require a container-runtime probe."""
    return not (sys.platform == "win32" or target == HOST_TARGET)


def _cross_build_runtime_missing(target: str, project_dir: Path) -> bool:
    """Return whether a non-Windows cross build lacks Docker and Podman.

    Examples
    --------
    ```python
    _cross_build_runtime_missing(HOST_TARGET, Path("."))  # False
    ```
    """
    if not _requires_container_runtime(target):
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
        artefact inspection must use the same root as Cargo.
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


_packaging_utils = _import_packaging_utils()
BASE_PROJECT = _packaging_utils.packaging_project(process_environment=dict(os.environ))
TOOLCHAIN_VERSION = (
    (Path(__file__).resolve().parents[1] / "TOOLCHAIN_VERSION")
    .read_text(encoding="utf-8")
    .strip()
)
HOST_TARGET = runtime_module.DEFAULT_HOST_TARGET

_targets = _available_targets()
TARGET_PARAMS = [_param_for_target(target) for target in _targets]
