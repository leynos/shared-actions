"""Check executable-bit handling in the package helper and its CLI.

The cases verify permission decisions directly and at the packager boundary.
The packaging module is reloaded for each fixture consumer.
"""

from __future__ import annotations

import importlib
import stat
import sys
import types
import typing as typ

import _packaging_utils as pkg_utils
import pytest
from _nfpm_test_support import _FakeBoundCommand

if typ.TYPE_CHECKING:
    import os
    from pathlib import Path


@pytest.fixture
def packaging_module() -> types.ModuleType:
    """Reload the packaging script to provide a clean module instance."""
    return importlib.reload(pkg_utils.packaging_script)


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix permissions not supported on Windows"
)
def test_ensure_executable_permissions_sets_exec_bits(
    packaging_module: types.ModuleType, tmp_path: Path
) -> None:
    """Helper restores execute permissions without clobbering other bits."""
    binary = tmp_path / "bin"
    binary.write_bytes(b"#!/bin/sh\n")
    binary.chmod(0o640)

    mode = packaging_module._ensure_executable_permissions(binary)

    assert mode is not None
    assert stat.S_IMODE(mode) == 0o751
    resulting = binary.stat().st_mode & 0o777
    assert resulting & stat.S_IXUSR
    assert resulting & stat.S_IXGRP
    assert resulting & stat.S_IXOTH
    assert resulting & stat.S_IRUSR
    assert resulting & stat.S_IWUSR


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix permissions not supported on Windows"
)
def test_ensure_executable_permissions_returns_existing_mode(
    packaging_module: types.ModuleType, tmp_path: Path
) -> None:
    """Helper returns the original mode when execute bits are already set."""
    binary = tmp_path / "bin"
    binary.write_bytes(b"#!/bin/sh\n")
    binary.chmod(0o755)

    original_mode = binary.stat().st_mode
    result = packaging_module._ensure_executable_permissions(binary)

    assert result == original_mode
    assert binary.stat().st_mode == original_mode


def test_ensure_executable_permissions_skips_on_windows(
    packaging_module: types.ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows platforms skip chmod adjustments to avoid unsupported operations."""
    binary = tmp_path / "bin"
    binary.write_bytes(b"echo")
    binary.chmod(0o640)
    original_mode = binary.stat().st_mode

    monkeypatch.setattr(packaging_module, "os", types.SimpleNamespace(name="nt"))

    result = packaging_module._ensure_executable_permissions(binary)

    assert result is None
    assert binary.stat().st_mode == original_mode


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix permissions not supported on Windows"
)
def test_ensure_executable_permissions_returns_none_when_stat_unavailable(
    packaging_module: types.ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stat failures are surfaced by returning ``None`` without chmod attempts."""
    binary = tmp_path / "bin"
    binary.write_bytes(b"#!/bin/sh\n")
    binary.chmod(0o640)

    original_stat = packaging_module.Path.stat
    original_chmod = packaging_module.Path.chmod

    def failing_stat(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:  # type: ignore[override]
        """Raise ``OSError`` for *binary*, else defer to the real ``stat``."""
        if self == binary:
            message = "stat unavailable"
            raise OSError(message)
        return original_stat(self, follow_symlinks=follow_symlinks)

    def failing_chmod(self: Path, mode: int) -> None:  # type: ignore[override]
        """Fail the test if *binary* is chmodded, else defer to the real chmod."""
        if self == binary:
            pytest.fail("chmod should not be attempted when stat fails")
        original_chmod(self, mode)

    monkeypatch.setattr(packaging_module.Path, "stat", failing_stat)
    monkeypatch.setattr(packaging_module.Path, "chmod", failing_chmod)

    result = packaging_module._ensure_executable_permissions(binary)

    assert result is None


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix permissions not supported on Windows"
)
def test_main_reinstates_binary_execute_permissions(
    packaging_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The CLI normalizes binary modes before invoking nfpm."""
    target = "x86_64-unknown-linux-gnu"
    release_dir = tmp_path / "target" / target / "release"
    release_dir.mkdir(parents=True)
    binary = release_dir / "toy"
    binary.write_bytes(b"#!/bin/sh\n")
    binary.chmod(0o640)

    outdir = tmp_path / "dist"
    config_out = tmp_path / "nfpm.yaml"

    monkeypatch.setattr(
        packaging_module, "get_command", lambda _: _FakeBoundCommand("nfpm")
    )
    monkeypatch.setattr(packaging_module, "run_cmd", lambda *_, **__: None)

    packaging_module.main(
        bin_name="toy",
        version="1.2.3",
        formats=["deb"],
        target=target,
        binary_dir=tmp_path / "target",
        outdir=outdir,
        config_out=config_out,
    )

    mode = binary.stat().st_mode & 0o777
    assert mode & stat.S_IXUSR
    assert mode & stat.S_IXGRP
    assert mode & stat.S_IXOTH


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix permissions not supported on Windows"
)
def test_main_presents_executable_binary_to_nfpm(
    packaging_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The package command receives a source binary with normalized execute bits."""
    target = "x86_64-unknown-linux-gnu"
    release_dir = tmp_path / "target" / target / "release"
    release_dir.mkdir(parents=True)
    binary = release_dir / "toy"
    binary.write_bytes(b"#!/bin/sh\n")
    binary.chmod(0o640)

    outdir = tmp_path / "dist"
    config_out = tmp_path / "nfpm.yaml"
    observed_modes: list[int] = []

    def record_nfpm_command(
        command: _FakeBoundCommand, *_args: object, **_kwargs: object
    ) -> None:
        """Observe the source mode when the real CLI reaches the packager seam."""
        arguments = command.formulate()
        assert arguments[0] == "nfpm", "The CLI must invoke the configured packager"
        assert arguments[1:3] == ["package", "--packager"], (
            "The observation must come from an nFPM package invocation"
        )
        observed_modes.append(stat.S_IMODE(binary.stat().st_mode))

    monkeypatch.setattr(
        packaging_module, "get_command", lambda _: _FakeBoundCommand("nfpm")
    )
    monkeypatch.setattr(packaging_module, "run_cmd", record_nfpm_command)

    packaging_module.main(
        bin_name="toy",
        version="1.2.3",
        formats=["deb"],
        target=target,
        binary_dir=tmp_path / "target",
        outdir=outdir,
        config_out=config_out,
    )

    assert observed_modes == [0o751], (
        "nFPM must receive the source with execute bits and original read/write bits"
    )
