"""Fixtures shared by the ci-telemetry tests."""

from __future__ import annotations

import typing as typ

import pytest

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def blocked_state(tmp_path: Path) -> Path:
    """Return a runner temp directory in which no state can be written.

    A file sits where the state directory goes. Unlike a permission bit, this
    also holds when the tests run as root.
    """
    (tmp_path / "ci-telemetry").write_text("", encoding="utf-8")
    return tmp_path
