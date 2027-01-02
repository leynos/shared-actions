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
_REVISION = "4f8e7587eef0a22e20fc669bc5a182d10c7e38fc"
_BASE = "d58d31e7fb9803d0479ba69caa3e077e2653152ab179caa7f8dce7405d60a1d6"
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
import preflight

root = Path(sys.argv.pop())
devices = {"builder": -1, "work": -2, "reports": -3}
runner = preflight._Runner(
    host="fixture", system=("Linux", "x86_64"), wrappers=("", ""),
    group=root, root=root, volume=lambda path: (devices[path.name], 1)
)
preflight._cli(runner)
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
    ("filename", "instruction"),
    [
        ("Dockerfile", f"FROM docker.io/library/buildpack-deps@sha256:{_BASE} AS base"),
        (
            "Dockerfile",
            (
                "git fetch --depth=1 https://github.com/leynos/paralegal.git "
                f"{_REVISION} &&"
            ),
        ),
        ("Dockerfile", "git checkout --detach FETCH_HEAD &&"),
        ("Dockerfile", f"grep -Fx {_REVISION} /opt/revision &&"),
        ("Dockerfile", f"echo '{_LOCK}  Cargo.lock' > /opt/lock.sha256 &&"),
        ("Dockerfile", "sha256sum -c /opt/lock.sha256 && cargo fetch --locked"),
        ("Dockerfile", "done < /opt/nightly.sha256"),
        ("Dockerfile", 'echo "$hash  $archive" | sha256sum -c -;'),
        ("probe.sh", f"grep -Fx {_REVISION} /opt/revision"),
        ("probe.sh", f"grep -Fx '{_LOCK}  Cargo.lock' /opt/lock.sha256"),
        (
            "probe.sh",
            (
                r"""printf '%s\n' "$cargo_version" | """
                """grep -Fx 'cargo 0.98.0-nightly (7ecf0285e 2026-04-18)'"""
            ),
        ),
        (
            "probe.sh",
            (
                r"""printf '%s\n' "$compiler" | """
                """grep -Fx 'commit-hash: e22c616e4e87914135c1db261a03e0437255335e'"""
            ),
        ),
    ],
)
def test_candidate_pins(filename: str, instruction: str) -> None:
    """Require the reviewed identity at the point where it is used.

    Parameters
    ----------
    filename : str
        Build recipe or runtime verification script.
    instruction : str
        Complete instruction after stripping indentation and continuation.
    """
    lines = (_IMAGE / filename).read_text().splitlines()
    commands = {line.strip().removesuffix(" \\") for line in lines}
    assert instruction in commands, f"missing pin check in {filename}: {instruction}"


def test_builder_linker_layout() -> None:
    """Require the Linux linker's Rustup view before the offline build."""
    recipe = (_IMAGE / "Dockerfile").read_text()
    base, stages = recipe.split("\nFROM base AS builder\n")
    builder, runtime = stages.split("\nFROM base\n")
    setup, _ = builder.split("\nRUN --network=none cargo build ")
    expected = [
        "ENV RUSTUP_HOME=/rustup",
        "ENV RUSTUP_TOOLCHAIN=nightly-2026-04-20-x86_64-unknown-linux-gnu",
        'RUN mkdir -p "$RUSTUP_HOME/toolchains" &&',
        'ln -s "$PARALEGAL_SYSROOT" "$RUSTUP_HOME/toolchains/$RUSTUP_TOOLCHAIN" &&',
        (
            'test "$(realpath -e "$RUSTUP_HOME/toolchains/$RUSTUP_TOOLCHAIN/lib")"'
            " = /opt/toolchain/lib"
        ),
    ]
    lines = [line.strip().removesuffix(" \\") for line in setup.splitlines()]
    assert lines[-len(expected) :] == expected, "missing builder linker setup"
    assert "RUSTUP_" not in base + runtime, "Rustup layout leaked into runtime"
