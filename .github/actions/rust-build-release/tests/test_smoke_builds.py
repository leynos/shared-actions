"""Exercise rust-build-release target builds and toolchain failures.

Use ``_smoke_toolchain_scope`` to hold preparation and action execution under
packaging's shared per-user rustup lock without nested acquisitions.
"""

from __future__ import annotations

import shutil
import sys
import typing as typ
from pathlib import Path

import pytest
from _smoke_support import (
    HOST_TARGET,
    TARGET_PARAMS,
    TOOLCHAIN_VERSION,
    _cross_build_runtime_missing,
    _windows_aarch64_gnu_linker_missing,
    run_script,
)
from _smoke_toolchain_scope import (
    serialized_toolchain_use as serialized_toolchain_use,
)
from _smoke_toolchain_scope import (
    toolchain_lock as toolchain_lock,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from test_support.packaging_targets import PackagingProject as _PackagingProject


@pytest.mark.parametrize("target", TARGET_PARAMS)
def test_action_builds_release_binary_and_manpage(
    target: str,
    ensure_toolchain_ready: cabc.Callable[[str, str], None],
    packaging_project_paths: _PackagingProject,
) -> None:
    """Build the selected target and verify its binary and generated man page.

    Parameters
    ----------
    target : str
        Host or available cross-compilation triple selected by ``TARGET_PARAMS``.
    ensure_toolchain_ready : Callable[[str, str], None]
        Ensure the repository's pinned toolchain and host target are installed.
    packaging_project_paths : PackagingProject
        Fixture paths with a frozen Cargo target root for this build.
    """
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
    """Reject an unset target after resolving the fixture's frozen root.

    Parameters
    ----------
    packaging_project_paths : PackagingProject
        Fixture source/build paths and its selected Cargo output root.
    """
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
    """Surface the rustup error for an unavailable toolchain name.

    Parameters
    ----------
    packaging_project_paths : PackagingProject
        Fixture source/build paths and its selected Cargo output root.
    """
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
    ensure_toolchain_ready: cabc.Callable[[str, str], None],
    packaging_project_paths: _PackagingProject,
) -> None:
    """Reject a target triple absent from the valid host toolchain.

    Parameters
    ----------
    ensure_toolchain_ready : Callable[[str, str], None]
        Ensure the repository's pinned host toolchain is installed.
    packaging_project_paths : PackagingProject
        Fixture source/build paths and its selected Cargo output root.
    """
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
    ensure_toolchain_ready: cabc.Callable[[str, str], None],
    packaging_project_paths: _PackagingProject,
) -> None:
    """Accept a toolchain name that includes its host target triple.

    Parameters
    ----------
    ensure_toolchain_ready : Callable[[str, str], None]
        Ensure the repository's pinned host toolchain is installed.
    packaging_project_paths : PackagingProject
        Fixture source/build paths and its selected Cargo output root.
    """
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
