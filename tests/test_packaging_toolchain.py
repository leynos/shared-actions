"""Direct contracts for rustup installation lock ownership."""

from __future__ import annotations

import sys
import typing as typ
from types import SimpleNamespace

import pytest

from test_support import packaging_toolchain

if typ.TYPE_CHECKING:
    from pathlib import Path


def _is_lock_available(lock_path: Path) -> bool:
    """Try the same file lock without waiting for another owner."""
    import fcntl

    with lock_path.open("a+", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(handle, fcntl.LOCK_UN)
    return True


def test_injected_rustup_lock_path_is_exclusive_and_released_after_error(
    tmp_path: Path,
) -> None:
    """Injected lock identity serializes callers and releases after errors."""
    pytest.importorskip("fcntl")
    lock_path = tmp_path / "rustup-install.lock"
    failure = RuntimeError("installation failed")
    with pytest.raises(RuntimeError, match="installation failed"):
        _fail_with_held_lock(lock_path, failure)
    assert _is_lock_available(lock_path), "The lock must release after an exception"


def _fail_with_held_lock(lock_path: Path, failure: RuntimeError) -> None:
    """Assert lock ownership before raising the controlled installation failure."""
    with packaging_toolchain._toolchain_install_lock(lock_path=lock_path):
        assert lock_path.is_file(), "The injected lock path must be opened"
        assert not _is_lock_available(lock_path), (
            "A second descriptor must not acquire the held lock"
        )
        raise failure


def test_default_rustup_lock_keeps_per_user_tempfile_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Default location remains temp/shared-actions-rustup-install-uid.lock."""
    pytest.importorskip("fcntl")
    monkeypatch.setattr(
        packaging_toolchain,
        "tempfile",
        SimpleNamespace(gettempdir=lambda: str(tmp_path)),
    )
    monkeypatch.setattr(
        packaging_toolchain,
        "os",
        SimpleNamespace(getuid=lambda: 4321),
    )
    lock_path = tmp_path / "shared-actions-rustup-install-4321.lock"
    with packaging_toolchain._toolchain_install_lock():
        assert lock_path.is_file(), "Default lock identity must preserve the user ID"
        assert not _is_lock_available(lock_path), "The default path must be locked"
    assert _is_lock_available(lock_path), "The default lock must release after exit"


def test_missing_fcntl_preserves_the_platform_noop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Platforms without fcntl still yield without opening a lock path."""
    lock_path = tmp_path / "rustup-install.lock"
    monkeypatch.setitem(sys.modules, "fcntl", None)
    with packaging_toolchain._toolchain_install_lock(lock_path=lock_path):
        assert not lock_path.exists(), "Without fcntl the lock remains a no-op"
