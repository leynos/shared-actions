"""Check executable-bit handling in the package helper and its CLI.

The cases verify permission decisions directly and at the packager boundary.
The packaging module is reloaded for each fixture consumer.
"""

from __future__ import annotations

import importlib
import shutil
import stat
import sys
import types
import typing as typ

import _packaging_utils as pkg_utils
import pytest
from _nfpm_test_support import _FakeBoundCommand
from plumbum.commands.processes import ProcessExecutionError

if typ.TYPE_CHECKING:
    import os
    from pathlib import Path


@pytest.fixture
def packaging_module() -> types.ModuleType:
    """Reload the packaging script to provide a clean module instance.

    Returns
    -------
    ModuleType
        A freshly reloaded package module for the current test.
    """
    return importlib.reload(pkg_utils.packaging_script)


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix permissions not supported on Windows"
)
def test_ensure_executable_permissions_sets_exec_bits(
    packaging_module: types.ModuleType, tmp_path: Path
) -> None:
    """Restore execute permissions without clobbering other file bits.

    Parameters
    ----------
    packaging_module : ModuleType
        Reloaded package module containing the permission helper.
    tmp_path : Path
        Test-owned directory for the synthetic binary.
    """
    binary = tmp_path / "bin"
    binary.write_bytes(b"#!/bin/sh\n")
    binary.chmod(0o640)

    mode = packaging_module._ensure_executable_permissions(binary)

    assert mode is not None, "the adjusted binary mode must be returned"
    assert stat.S_IMODE(mode) == 0o751, (
        "the adjusted mode must preserve read/write bits"
    )
    resulting = binary.stat().st_mode & 0o777
    assert resulting & stat.S_IXUSR, "the owner execute bit must be set"
    assert resulting & stat.S_IXGRP, "the group execute bit must be set"
    assert resulting & stat.S_IXOTH, "the other execute bit must be set"
    assert resulting & stat.S_IRUSR, "the owner read bit must be preserved"
    assert resulting & stat.S_IWUSR, "the owner write bit must be preserved"


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix permissions not supported on Windows"
)
def test_ensure_executable_permissions_returns_existing_mode(
    packaging_module: types.ModuleType, tmp_path: Path
) -> None:
    """Return the original mode when execute bits are already set.

    Parameters
    ----------
    packaging_module : ModuleType
        Reloaded package module containing the permission helper.
    tmp_path : Path
        Test-owned directory for the synthetic binary.
    """
    binary = tmp_path / "bin"
    binary.write_bytes(b"#!/bin/sh\n")
    binary.chmod(0o755)

    original_mode = binary.stat().st_mode
    result = packaging_module._ensure_executable_permissions(binary)

    assert result == original_mode, "an already executable binary must keep its mode"
    assert binary.stat().st_mode == original_mode, (
        "the helper must not chmod an unchanged binary"
    )


def test_ensure_executable_permissions_skips_on_windows(
    packaging_module: types.ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip chmod adjustments on Windows to avoid unsupported operations.

    Parameters
    ----------
    packaging_module : ModuleType
        Reloaded package module containing the permission helper.
    tmp_path : Path
        Test-owned directory for the synthetic binary.
    monkeypatch : pytest.MonkeyPatch
        Replaces the module platform marker with a Windows marker.
    """
    binary = tmp_path / "bin"
    binary.write_bytes(b"echo")
    binary.chmod(0o640)
    original_mode = binary.stat().st_mode

    monkeypatch.setattr(packaging_module, "os", types.SimpleNamespace(name="nt"))

    result = packaging_module._ensure_executable_permissions(binary)

    assert result is None, "Windows must report that no permission adjustment was made"
    assert binary.stat().st_mode == original_mode, (
        "Windows must leave the binary mode unchanged"
    )


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix permissions not supported on Windows"
)
def test_ensure_executable_permissions_returns_none_when_stat_unavailable(
    packaging_module: types.ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Return ``None`` on stat failure without attempting chmod.

    Parameters
    ----------
    packaging_module : ModuleType
        Reloaded package module containing the permission helper.
    tmp_path : Path
        Test-owned directory for the synthetic binary.
    monkeypatch : pytest.MonkeyPatch
        Makes stat fail for the synthetic binary and observes chmod attempts.
    """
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

    assert result is None, "an unavailable file mode must be reported as unadjusted"


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix permissions not supported on Windows"
)
def test_main_reinstates_binary_execute_permissions(
    packaging_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Normalize binary modes before invoking nFPM.

    Parameters
    ----------
    packaging_module : ModuleType
        Reloaded package module exposing the CLI entry point.
    monkeypatch : pytest.MonkeyPatch
        Replaces the packager command and invocation boundary.
    tmp_path : Path
        Test-owned directory for the target binary and package outputs.
    """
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
    assert mode & stat.S_IXUSR, "the CLI must set the owner execute bit"
    assert mode & stat.S_IXGRP, "the CLI must set the group execute bit"
    assert mode & stat.S_IXOTH, "the CLI must set the other execute bit"


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix permissions not supported on Windows"
)
def test_main_presents_executable_binary_to_nfpm(
    packaging_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Present the source binary with normalized execute bits to nFPM.

    Parameters
    ----------
    packaging_module : ModuleType
        Reloaded package module exposing the CLI entry point.
    monkeypatch : pytest.MonkeyPatch
        Replaces the packager command and observes its invocation boundary.
    tmp_path : Path
        Test-owned directory for the target binary and package outputs.
    """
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


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix permissions not supported on Windows"
)
def test_main_keeps_binary_ownership_when_nfpm_fails(
    packaging_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Keep caller-owned input intact when nFPM fails after mode normalization.

    Parameters
    ----------
    packaging_module : ModuleType
        Reloaded package module exposing the CLI entry point.
    monkeypatch : pytest.MonkeyPatch
        Replaces nFPM invocation with a failure at the real command boundary.
    tmp_path : Path
        Test-owned directory containing borrowed input, owned copy and outputs.
    """
    target = "x86_64-unknown-linux-gnu"
    borrowed = tmp_path / "borrowed" / target / "release" / "toy"
    borrowed.parent.mkdir(parents=True)
    borrowed_bytes = b"synthetic borrowed binary"
    borrowed.write_bytes(borrowed_bytes)
    borrowed.chmod(0o750)

    binary_root = tmp_path / "owned-target"
    owned = binary_root / target / "release" / "toy"
    owned.parent.mkdir(parents=True)
    shutil.copy2(borrowed, owned)
    owned.chmod(0o640)
    observed_modes: list[int] = []

    def fail_nfpm(
        command: _FakeBoundCommand, *_args: object, **_kwargs: object
    ) -> None:
        """Fail at nFPM after recording the mode of its owned input."""
        arguments = command.formulate()
        assert arguments[:4] == ["nfpm", "package", "--packager", "deb"], (
            "the failure must occur at the actual nFPM package invocation"
        )
        observed_modes.append(stat.S_IMODE(owned.stat().st_mode))
        raise ProcessExecutionError(arguments, 23, "", "controlled nFPM failure")

    monkeypatch.setattr(
        packaging_module, "get_command", lambda _: _FakeBoundCommand("nfpm")
    )
    monkeypatch.setattr(packaging_module, "run_cmd", fail_nfpm)

    with pytest.raises(SystemExit) as failure:
        packaging_module.main(
            bin_name="toy",
            version="1.2.3",
            formats=["deb"],
            target=target,
            binary_dir=binary_root,
            outdir=tmp_path / "dist",
            config_out=tmp_path / "nfpm.yaml",
        )

    assert failure.value.code == 23, "the CLI must preserve nFPM's failure code"
    assert observed_modes == [0o751], (
        "nFPM must see normalized permissions before failing"
    )
    assert owned.is_file(), "the CLI must retain the caller-owned package input"
    assert owned.read_bytes() == borrowed_bytes, (
        "mode normalization must not alter input bytes"
    )
    assert borrowed.read_bytes() == borrowed_bytes, (
        "the borrowed binary bytes must remain unchanged"
    )
    assert stat.S_IMODE(borrowed.stat().st_mode) == 0o750, (
        "the borrowed binary mode must remain unchanged"
    )
