"""Exercise the standalone coverage command against LLVM export fixtures."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ACTION = Path(__file__).resolve().parents[2] / "ratchet-coverage"
pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX fake Cargo")


def _run(
    tmp_path: Path, payload: str, args: str = "--workspace"
) -> subprocess.CompletedProcess[str]:
    """Run the shipped CLI with a local cargo that writes the requested export."""
    cargo = tmp_path / "cargo"
    cargo.write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' \"$@\" >> argv\n"
        "echo 'first file 1.00%'\n"
        'cp fixture "$5"\n'
    )
    cargo.chmod(0o755)
    (tmp_path / "fixture").write_text(payload)
    env = {
        **os.environ,
        "PATH": os.pathsep.join((str(tmp_path), os.environ["PATH"])),
        "GITHUB_ACTION_PATH": str(ACTION),
        "GITHUB_OUTPUT": str(tmp_path / "outputs"),
        "INPUT_ARGS": args,
    }
    return subprocess.run(  # noqa: S603,TID251 - exercise a shipped command.
        [sys.executable, str(ACTION / "scripts/run_coverage.py")],
        env=env,
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
        timeout=20,
    )


@pytest.mark.parametrize(
    ("hit", "total", "expected"), [(6, 9, "66.67"), (0, 0, "0.00")]
)
def test_one_aggregate_export(
    tmp_path: Path, hit: int, total: int, expected: str
) -> None:
    """Ignore file and region percentages and collect a single summary."""
    totals = {"lines": {"covered": hit, "count": total}, "regions": {"percent": 2}}
    result = _run(tmp_path, json.dumps({"data": [{"totals": totals}]}))
    assert result.returncode == 0, result.stderr
    argv = (tmp_path / "argv").read_text().splitlines()
    assert argv[:4] == ["llvm-cov", "--json", "--summary-only", "--output-path"]
    assert argv[5:] == ["--workspace"]
    assert (tmp_path / "outputs").read_text() == f"percent={expected}\n"


@pytest.mark.parametrize(
    "payload",
    [
        "invalid",
        "{}",
        '{"data":[{},{}]}',
        '{"data":[{"totals":{"lines":{"covered":true,"count":1}}}]}',
        '{"data":[{"totals":{"lines":{"covered":2,"count":1}}}]}',
    ],
)
def test_invalid_summary_fails(tmp_path: Path, payload: str) -> None:
    """Malformed counts never publish a figure."""
    result = _run(tmp_path, payload)
    assert result.returncode == 1
    assert "Invalid cargo-llvm-cov summary" in result.stderr
    assert not (tmp_path / "outputs").exists()


@pytest.mark.parametrize("args", ["--output-path other", "--output-dir=foo", "--lcov"])
def test_conflicting_args_fail(tmp_path: Path, args: str) -> None:
    """Reject report overrides before invoking Cargo."""
    result = _run(tmp_path, "", args)
    assert result.returncode == 2
    assert not (tmp_path / "argv").exists()
