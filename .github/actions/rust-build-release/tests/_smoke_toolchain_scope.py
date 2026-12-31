"""Serialize smoke tests through the shared packaging toolchain lock.

Use ``test_support.packaging_toolchain`` to protect each complete smoke invocation,
so preparation and the action share the per-user lock used by packaging builds.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest

from test_support.packaging_toolchain import _toolchain_install_lock

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import contextlib


TOOLCHAIN_VERSION = (
    (Path(__file__).resolve().parents[1] / "TOOLCHAIN_VERSION")
    .read_text(encoding="utf-8")
    .strip()
)


@pytest.fixture
def toolchain_lock() -> cabc.Callable[[], contextlib.AbstractContextManager[None]]:
    """Provide the shared per-user rustup installation lock.

    Returns
    -------
    Callable[[], AbstractContextManager[None]]
        The same lock used by packaging build consumers, with its normal path.
    """
    return _toolchain_install_lock


@pytest.fixture(autouse=True)
def serialized_toolchain_use(
    toolchain_lock: cabc.Callable[[], contextlib.AbstractContextManager[None]],
) -> cabc.Iterator[None]:
    """Keep toolchain preparation and action use within one shared lock scope.

    Parameters
    ----------
    toolchain_lock : Callable[[], AbstractContextManager[None]]
        Shared per-user lock provider; regression tests can inject an owned path.

    Yields
    ------
    None
        Control to the smoke test while the per-user rustup lock remains held.

    Notes
    -----
    Import this fixture into modules that run real toolchain preparation or
    actions. Do not acquire the same lock again inside its scope; packaging
    build consumers already own their separate install-and-build scope.
    """
    with toolchain_lock():
        yield
