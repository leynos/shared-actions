"""Hold the helper to real uv where a fake cannot show how uv parses a line."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

GATE = Path(__file__).resolve().parents[1] / "uv_gate.py"
UV = shutil.which("uv")
pytestmark = pytest.mark.skipif(
    UV is None or sys.platform == "win32", reason="needs a POSIX uv"
)


def test_an_option_after_the_separator_is_a_command_name_to_uv(tmp_path: Path) -> None:
    """`run -- --no-offline` must try to spawn it, not switch uv online."""
    assert UV is not None, "a uv on PATH is required"
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "probe"\nversion = "0"\nrequires-python = ">=3.10"\n',
        encoding="utf-8",
    )
    lock = subprocess.Popen([UV, "lock", "--offline"], cwd=tmp_path)  # noqa: S603  # fixed argv, no shell
    assert lock.wait() == 0, "uv lock failed"
    gate = subprocess.Popen(  # noqa: S603  # fixed argv, no shell
        [sys.executable, str(GATE), "run", "--", "--no-offline", "python", "-V"],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out, err = gate.communicate(timeout=60)
    assert gate.returncode != 0, out
    assert "Failed to spawn" in err, err
    assert "--no-offline" in err, err
