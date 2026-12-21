"""Tests for the fake coverage ``python`` used by the integration tests."""

from __future__ import annotations

import os
import subprocess
import sys
import typing as typ

import pytest
from _coverage_python_fake import write_coverage_python

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.skipif(sys.platform == "win32", reason="the fake is a POSIX sh script")
def test_coverage_python_fake_refuses_re_entry(tmp_path: Path) -> None:
    """A fake reached again from its own delegation exits instead of recursing."""
    coverage_python, argv_log = write_coverage_python(tmp_path)

    result = subprocess.run(  # noqa: S603,TID251 - exercise the shell script.
        [str(coverage_python)],
        env={**os.environ, "GC_FAKE_COVERAGE_PYTHON_ENTERED": "1"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 97, result.stderr
    assert "fake coverage python re-entered; refusing to recurse" in result.stderr
    assert not argv_log.exists(), "a re-entered fake must stop before delegating"
