"""Hold the helper to real uv where a fake cannot show how uv parses a line."""

from __future__ import annotations

import shutil
import subprocess  # noqa: S404 - fixed argv only, no shell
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
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "probe"\nversion = "0"\nrequires-python = ">=3.10"\n',
        encoding="utf-8",
    )
    subprocess.run([UV, "lock", "--offline"], cwd=tmp_path, check=True)  # noqa: S603
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(GATE), "run", "--", "--no-offline", "python", "-V"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0, result.stdout
    assert "Failed to spawn" in result.stderr, result.stderr
    assert "--no-offline" in result.stderr, result.stderr
