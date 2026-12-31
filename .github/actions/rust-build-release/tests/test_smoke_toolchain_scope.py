"""Prove smoke callbacks stay inside the shared rustup lock scope."""

from __future__ import annotations

import dataclasses as dc
import typing as typ
from pathlib import Path

import pytest
from _smoke_toolchain_scope import TOOLCHAIN_VERSION
from _smoke_toolchain_scope import (
    serialized_toolchain_use as serialized_toolchain_use,
)

from test_support.packaging_toolchain import _toolchain_install_lock

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import contextlib
    from types import ModuleType


@dc.dataclass(frozen=True, slots=True)
class _OwnedLockProvider:
    """Expose one test-owned path through the real rustup lock provider."""

    path: Path

    def __call__(self) -> contextlib.AbstractContextManager[None]:
        """Acquire the real lock implementation at this test's path."""
        return _toolchain_install_lock(lock_path=self.path)


def _lock_is_available(
    path: Path,
) -> bool:
    """Check availability using a separate non-blocking file descriptor."""
    import fcntl

    with path.open("a+", encoding="utf-8") as lock_file:
        try:
            fcntl.flock(
                lock_file.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )
        except BlockingIOError:
            return False
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        return True


@pytest.fixture
def toolchain_lock(
    tmp_path: Path,
) -> cabc.Iterator[_OwnedLockProvider]:
    """Inject an isolated real lock and prove autouse teardown releases it.

    Parameters
    ----------
    tmp_path : Path
        Pytest-owned directory for the isolated lock file.

    Yields
    ------
    _OwnedLockProvider
        Provider for the real rustup lock implementation at the isolated path.
    """
    pytest.importorskip("fcntl")
    provider = _OwnedLockProvider(tmp_path / "shared-rustup.lock")
    yield provider
    assert _lock_is_available(provider.path), (
        "the smoke fixture must release its lock after each test"
    )


def _record_locked_phase(
    phase: str, provider: _OwnedLockProvider, phases: list[str]
) -> None:
    """Record a phase only while the shared smoke lock blocks another opener."""
    phases.append(phase)
    assert not _lock_is_available(provider.path), (
        f"the shared rustup lock must remain held during {phase}"
    )


def _invoke_smoke_callbacks(
    prepare: cabc.Callable[[], None], action: cabc.Callable[[], None]
) -> None:
    """Run toolchain preparation before the action callback."""
    prepare()
    action()


@pytest.mark.parametrize(
    "action_failure",
    [False, True],
    ids=("success", "action-error"),
)
def test_smoke_callbacks_share_lock_until_scope_exit(
    *, action_failure: bool, toolchain_lock: _OwnedLockProvider
) -> None:
    """Hold the real lock across preparation and action, including errors.

    Parameters
    ----------
    action_failure : bool
        Select successful action execution or a controlled action error.
    toolchain_lock : _OwnedLockProvider
        Injected provider for the isolated real rustup lock held by the
        autouse smoke fixture across both callbacks.
    """
    phases: list[str] = []

    def prepare() -> None:
        """Exercise the toolchain preparation phase."""
        _record_locked_phase("prepare", toolchain_lock, phases)

    def action() -> None:
        """Exercise the action phase and its controlled failure path."""
        _record_locked_phase("action", toolchain_lock, phases)
        if action_failure:
            message = "controlled action failure"
            raise RuntimeError(message)

    if action_failure:
        message = "controlled action failure"
        with pytest.raises(RuntimeError, match=message):
            _invoke_smoke_callbacks(prepare, action)
        assert not _lock_is_available(toolchain_lock.path), (
            "the lock must remain held after the action error is caught"
        )
    else:
        _invoke_smoke_callbacks(prepare, action)

    assert phases == ["prepare", "action"], (
        "preparation and action must both run in order"
    )


def test_packaging_manifest_selects_smoke_toolchain(
    toolchain_module: ModuleType,
) -> None:
    """The build action and its preparation fixture must request one channel."""
    project = Path(__file__).resolve().parents[4] / "rust-toy-app"
    assert (
        toolchain_module.read_manifest_rust_version(project, project / "Cargo.toml")
        == TOOLCHAIN_VERSION
    )
