"""Assertions shared by the linux-packages tests."""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from syspath_hack import add_to_syspath

add_to_syspath(Path(__file__).resolve().parents[1] / "scripts")
from packaging_errors import PackagingError

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def assert_packaging_error(action: cabc.Callable[[], object], reason: str) -> None:
    """Assert *action* raises ``PackagingError`` containing *reason*."""
    with pytest.raises(PackagingError) as excinfo:
        action()
    assert reason in str(excinfo.value), (  # noqa: S101 - assertion helper
        f"expected {reason!r} in {str(excinfo.value)!r}"
    )


__all__ = ["assert_packaging_error"]
