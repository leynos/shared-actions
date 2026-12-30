"""Exercise the Cyclopts process boundary and candidate image pins.

The wrapper case runs the installed script directly. The remaining cases
supply synthetic host observations in a child process so that production
callers cannot select alternate control paths or suppress admission checks.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from plumbum import local

from containers.paralegal import preflight
from test_support.plumbum_helpers import run_plumbum_command

_IMAGE = Path(preflight.__file__).parent
_SCRIPT = _IMAGE / "preflight.py"
_LOCK = "d141c1b03dc759342e399392f203d84d63a59d7a24267ed4eeb617189193a69b"


def test_wrapper_refusal() -> None:
    """Require the actual script to refuse a wrapper before reading controls."""
    environment = dict(os.environ)
    if not environment.get("RUSTC_WRAPPER"):
        environment["RUSTC_WRAPPER"] = "test-wrapper"
    result = run_plumbum_command(local[sys.executable][str(_SCRIPT)], env=environment)
    assert result.returncode == 2, result.stderr
    report = json.loads(result.stdout)
    assert report["status"] == "infrastructure_error", "missing infrastructure error"
    assert report["reason"] == "active compiler wrapper", "unexpected refusal"
    assert "cgroup" not in report, "host refusal must precede inspection"


# Only the test process supplies synthetic observations. No compiler is invoked.
_SNAPSHOT = """
import sys
from pathlib import Path
from types import SimpleNamespace
import preflight

preflight._GROUP = preflight._ROOT = Path(sys.argv.pop())
preflight.platform = SimpleNamespace(
    system=lambda: "Linux", machine=lambda: "x86_64", node=lambda: "fixture"
)
preflight.os = SimpleNamespace(getenv=lambda name: None)
devices = {"builder": -1, "work": -2, "reports": -3}
preflight._volume = lambda path: (devices[path.name], 1)
preflight._cli()
"""


@pytest.mark.parametrize(
    ("control", "exit_code", "reason"),
    [
        (None, 3, "resource snapshot"),
        ("cgroup.kill", 2, "cgroup.kill"),
        ("memory.max", 2, "memory.max"),
    ],
)
def test_snapshot_process(
    tmp_path: Path, control: str | None, exit_code: int, reason: str
) -> None:
    """Check JSON and exit semantics using a disposable cgroup directory.

    Parameters
    ----------
    tmp_path : Path
        Directory containing the control files read by the child.
    control : str or None
        Missing or mismatched control, if any.
    exit_code : int
        Expected process status.
    reason : str
        Expected diagnostic fragment.
    """
    controls = ("cpu.stat", "pids.peak", "memory.peak", "cgroup.events", "cgroup.kill")
    for name in controls:
        (tmp_path / name).write_text("0")
    for name, value in preflight._LIMITS.items():
        (tmp_path / name).write_text(value)
    if control == "cgroup.kill":
        (tmp_path / control).unlink()
    elif control == "memory.max":
        (tmp_path / control).write_text("1024")
    with local.cwd(_IMAGE):
        command = local[sys.executable]["-c", _SNAPSHOT, str(tmp_path)]
        result = run_plumbum_command(command)
    assert result.returncode == exit_code, result.stderr
    report = json.loads(result.stdout)
    expected = "unanalysed" if control is None else "infrastructure_error"
    assert report["status"] == expected, "incorrect outcome"
    assert reason in report["reason"], "missing reason"


@pytest.mark.parametrize(
    ("filename", "pin"),
    [
        ("Dockerfile", "4f8e7587eef0a22e20fc669bc5a182d10c7e38fc"),
        ("probe.sh", "4f8e7587eef0a22e20fc669bc5a182d10c7e38fc"),
        ("Dockerfile", _LOCK),
        ("probe.sh", _LOCK),
        ("probe.sh", "cargo 0.98.0-nightly (7ecf0285e 2026-04-18)"),
        ("probe.sh", "commit-hash: e22c616e4e87914135c1db261a03e0437255335e"),
    ],
)
def test_candidate_pins(filename: str, pin: str) -> None:
    """Detect drift from the reviewed fork, lock and compiler inventory.

    Parameters
    ----------
    filename : str
        Build recipe or runtime verification script.
    pin : str
        Reviewed input identity or expected tool version.
    """
    assert pin in (_IMAGE / filename).read_text(), f"unexpected pin in {filename}"
