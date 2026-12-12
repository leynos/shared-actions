"""Behaviour tests for the shared uv-cache prune script."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2] / ".github" / "scripts" / "prune_uv_cache.sh"
)

pytestmark = pytest.mark.skipif(os.name == "nt", reason="uses a POSIX uv command stub")

_SHEBANG = "#!/usr/bin/env bash\nset -euo pipefail\n"


def _write_uv(stubs: Path, body: str) -> None:
    """Write an executable uv stub recording each call."""
    uv = stubs / "uv"
    uv.write_text(_SHEBANG + body, encoding="utf-8")
    uv.chmod(0o755)


def _run(
    tmp_path: Path, body: str, *, attempts: int = 3
) -> tuple[subprocess.CompletedProcess[str], list[str], str]:
    """Run the prune script against a uv stub and return its evidence."""
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    calls = tmp_path / "calls"
    summary = tmp_path / "summary"
    _write_uv(stubs, body)
    env = {
        **os.environ,
        "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}",
        "UV_CALLS": calls.as_posix(),
        "GITHUB_STEP_SUMMARY": summary.as_posix(),
        "PRUNE_UV_ATTEMPTS": str(attempts),
        "PRUNE_UV_RETRY_DELAY": "0",
    }
    env.pop("BASH_ENV", None)
    env.pop("ENV", None)
    bash = shutil.which("bash")
    if bash is None:  # pragma: no cover - environment guard
        pytest.skip("bash not found on PATH")
    completed = subprocess.run(  # noqa: S603,TID251 - exercise the shared script.
        [bash, SCRIPT.as_posix()],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    recorded = calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []
    summary_text = summary.read_text(encoding="utf-8") if summary.exists() else ""
    return completed, recorded, summary_text


def _busy_body() -> str:
    """Return a uv stub that reports ETXTBSY twice and then succeeds."""
    return (
        'printf "call\\n" >> "$UV_CALLS"\n'
        'if [ "$(wc -l < "$UV_CALLS")" -lt 3 ]; then\n'
        '  printf "Text file busy\\n" >&2\n'
        "  exit 126\n"
        "fi\n"
    )


def test_a_busy_uv_is_retried_until_the_prune_runs(tmp_path: Path) -> None:
    """The toolcache race is retried and the success metric is written."""
    result, calls, summary = _run(tmp_path, _busy_body())

    assert result.returncode == 0, result.stderr
    assert len(calls) == 3
    assert "uv-cache-prune.outcome=success" in summary


def test_a_real_uv_failure_is_not_retried(tmp_path: Path) -> None:
    """A non-ETXTBSY failure keeps its status and reports one attempt."""
    body = 'printf "call\\n" >> "$UV_CALLS"\nprintf "boom\\n" >&2\nexit 42\n'
    result, calls, summary = _run(tmp_path, body)

    assert result.returncode == 42
    assert len(calls) == 1
    assert "uv-cache-prune.outcome=failure" in summary


def test_an_exhausted_retry_budget_preserves_uv_status(tmp_path: Path) -> None:
    """A uv that stays busy fails after the attempts with its own status."""
    body = 'printf "call\\n" >> "$UV_CALLS"\nprintf "Text file busy\\n" >&2\nexit 126\n'
    result, calls, summary = _run(tmp_path, body, attempts=2)

    assert result.returncode == 126
    assert len(calls) == 2
    assert "uv-cache-prune.outcome=failure" in summary


def test_a_uv_exit_status_of_75_is_not_a_retry_signal(tmp_path: Path) -> None:
    """Only the busy text marks a retry; status 75 alone is a real failure."""
    body = (
        'printf "call\\n" >> "$UV_CALLS"\nprintf "temporary failure\\n" >&2\nexit 75\n'
    )
    result, calls, summary = _run(tmp_path, body)

    assert result.returncode == 75
    assert len(calls) == 1
    assert "uv-cache-prune.outcome=failure" in summary
