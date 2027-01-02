"""Exercise the resource inspection without Docker, Cargo or an approved VM."""

from __future__ import annotations

import dataclasses as dc
import json
import os
import subprocess
import sys
import types
import unittest.mock as mock
from pathlib import Path

import pytest

from containers.paralegal import preflight


@pytest.fixture
def runner(tmp_path: Path) -> preflight._Runner:
    """Supply synthetic kernel files and separate bounded volumes.

    Parameters
    ----------
    tmp_path : Path
        Real temporary directory containing simulated cgroup files.

    Returns
    -------
    preflight._Runner
        Host inputs with mock volumes and a real directory of control files.
    """
    values = {
        "cpu.max": "400000 100000",
        "memory.max": "7516192768",
        "memory.swap.max": "0",
        "pids.max": "512",
        "cpu.stat": "usage_usec 0",
        "memory.peak": "0",
        "pids.peak": "0",
        "cgroup.events": "populated 0",
        "cgroup.kill": "",
    }
    for name, value in values.items():
        (tmp_path / name).write_text(value)
    volumes = {
        "builder": (-1, 36 << 30),
        "work": (-2, 16 << 30),
        "reports": (-3, 2 << 30),
    }
    return preflight._Runner(
        host="candidate",
        system=("Linux", "x86_64"),
        wrappers=("", ""),
        group=tmp_path,
        root=tmp_path,
        volume=lambda path: volumes[path.name],
    )


def _result(
    runner: preflight._Runner, capsys: pytest.CaptureFixture[str], code: int
) -> dict[str, object]:
    """Require the diagnostic to fail closed and produce a single JSON record."""
    with pytest.raises(SystemExit) as caught:
        preflight._main(runner)
    assert caught.value.code == code, f"expected preflight exit {code}"
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(
    ("host", "environment"),
    [
        ("ROHGA.example", {}),
        ("ROHGA.example", {"RUSTC_WRAPPER": "wrapper"}),
        ("candidate", {"RUSTC_WRAPPER": "wrapper"}),
        ("candidate", {"RUSTC_WORKSPACE_WRAPPER": "wrapper"}),
    ],
)
def test_managed_host(
    runner: preflight._Runner,
    host: str,
    environment: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Check each admission signal without changing the process environment.

    Parameters
    ----------
    runner : preflight._Runner
        Matching resource profile with no ambient wrappers.
    host : str
        Simulated runner name, optionally including a domain.
    environment : dict[str, str]
        Compiler wrapper settings visible to the diagnostic.
    capsys : pytest.CaptureFixture[str]
        Capture the JSON refusal before any kernel inspection.
    """
    runner = dc.replace(
        runner,
        host=host,
        wrappers=(
            environment.get("RUSTC_WRAPPER", ""),
            environment.get("RUSTC_WORKSPACE_WRAPPER", ""),
        ),
    )
    result = _result(runner, capsys, 2)
    assert result["status"] == "infrastructure_error", "host was not refused"
    expected = "active compiler wrapper" if environment else "managed host"
    assert result["reason"] == expected, "incorrect refusal reason"
    assert not {"cgroup", "capacity_bytes"} & result.keys(), "unexpected inspection"


def test_snapshot_is_not_approval(
    runner: preflight._Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """Even matching counters cannot qualify a runner or a policy.

    Parameters
    ----------
    runner : preflight._Runner
        Synthetic host with matching limits.
    capsys : pytest.CaptureFixture[str]
        Capture the JSON report for the matching resource profile.
    """
    result = _result(runner, capsys, 3)
    assert result["status"] == "unanalysed", "snapshot must stay unanalysed"
    assert result["capacity_bytes"] == {
        "builder": 36 << 30,
        "work": 16 << 30,
        "reports": 2 << 30,
    }, "expected all three observed capacities"


@pytest.mark.parametrize(
    "name",
    [
        "cpu.max",
        "memory.max",
        "memory.swap.max",
        "pids.max",
        "cgroup.kill",
        "pids.peak",
        "memory.peak",
        "cpu.stat",
        "cgroup.events",
    ],
)
def test_missing_or_unlimited(
    runner: preflight._Runner, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    """A missing control or unlimited workload cannot reach the storage check.

    Parameters
    ----------
    runner : preflight._Runner
        Directory containing the simulated cgroup controls.
    capsys : pytest.CaptureFixture[str]
        Capture the report after the control fails.
    name : str
        Control to remove or set to an unlimited value.
    """
    if name.endswith(".max"):
        (runner.group / name).write_text("max")
    else:
        (runner.group / name).unlink()
    result = _result(runner, capsys, 2)
    assert result["status"] == "infrastructure_error", f"expected rejection of {name}"
    assert name in str(result["reason"]), f"missing diagnostic for {name}"
    assert "capacity_bytes" not in result, "storage checked after cgroup failure"


@pytest.mark.parametrize(
    ("builder", "rejected"),
    [((-2, 36 << 30), "work"), ((-1, (36 << 30) + 1), "builder")],
)
def test_shared_or_oversized_storage(
    runner: preflight._Runner,
    capsys: pytest.CaptureFixture[str],
    builder: tuple[int, int],
    rejected: str,
) -> None:
    """Change only the builder observation to isolate each storage failure.

    Parameters
    ----------
    runner : preflight._Runner
        Resource observations for the other volumes.
    capsys : pytest.CaptureFixture[str]
        Capture the report for the rejected storage layout.
    builder : tuple[int, int]
        Device number and capacity in bytes for the builder filesystem.
    rejected : str
        First volume that should expose the collision or excessive capacity.
    """
    original = runner.volume

    def observe(path: Path) -> tuple[int, int]:
        """Retain the fixture devices and limits for work and reports."""
        return builder if path.name == "builder" else original(path)

    runner = dc.replace(runner, volume=observe)
    result = _result(runner, capsys, 2)
    reason = str(result["reason"])
    assert f"volume: {rejected} " in reason, f"expected rejection of {rejected}"
    assert "cgroup" in result, "missing earlier cgroup observations"


@pytest.mark.parametrize("system", [("Darwin", "x86_64"), ("Linux", "aarch64")])
def test_wrong_platform(
    runner: preflight._Runner,
    system: tuple[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Reject the wrong operating system or architecture before inspection.

    Parameters
    ----------
    runner : preflight._Runner
        Host with otherwise matching resources.
    system : tuple[str, str]
        Operating system and machine to reject.
    capsys : pytest.CaptureFixture[str]
        Capture the platform failure.
    """
    result = _result(dc.replace(runner, system=system), capsys, 2)
    assert result["reason"] == "expected Linux amd64", "missing platform diagnostic"


def test_incorrect_cpu_limit(
    runner: preflight._Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject a finite CPU quota that differs from the agreed profile.

    Parameters
    ----------
    runner : preflight._Runner
        Simulated controls for the candidate runner.
    capsys : pytest.CaptureFixture[str]
        Capture the rejected control.
    """
    (runner.group / "cpu.max").write_text("200000 100000")
    result = _result(runner, capsys, 2)
    assert "cpu.max" in str(result["reason"]), "incorrect CPU budget accepted"


def test_non_mount(tmp_path: Path) -> None:
    """Reject an ordinary directory even on a sufficiently small filesystem.

    Parameters
    ----------
    tmp_path : Path
        Real directory inside the test filesystem.
    """
    with pytest.raises(ValueError, match="dedicated mount"):
        preflight._volume(tmp_path)


@pytest.mark.skipif(sys.platform == "win32", reason="Linux mount semantics")
def test_symlink(tmp_path: Path) -> None:
    """Reject a symlink even when its target is a real mount.

    Parameters
    ----------
    tmp_path : Path
        Directory for the disposable link.
    """
    link = tmp_path / "builder"
    link.symlink_to("/", target_is_directory=True)
    with (
        mock.patch.object(Path, "is_mount", return_value=True),
        pytest.raises(ValueError, match="dedicated mount"),
    ):
        preflight._volume(link)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux filesystem accounting")
@pytest.mark.parametrize("free", [0, 7])
def test_volume_capacity(tmp_path: Path, free: int) -> None:
    """Measure total capacity regardless of free or available blocks.

    Parameters
    ----------
    tmp_path : Path
        Directory providing a real device number.
    free : int
        Number of free blocks to report.
    """
    stats = types.SimpleNamespace(f_blocks=9, f_frsize=512, f_bavail=free, f_bfree=free)
    with (
        mock.patch.object(Path, "is_mount", return_value=True),
        mock.patch.object(os, "statvfs", return_value=stats),
    ):
        device, size = preflight._volume(tmp_path)
    assert device == tmp_path.stat().st_dev, "wrong backing device"
    assert size == 9 * 512, "expected total capacity in bytes"


def test_read_only_inspection(runner: preflight._Runner) -> None:
    """Require a complete resource query without writes or child processes.

    Parameters
    ----------
    runner : preflight._Runner
        Host with real temporary control files.
    """

    def snapshot() -> dict[str, tuple[bytes, int]]:
        """Record control contents and modification times."""
        return {
            p.name: (p.read_bytes(), p.stat().st_mtime_ns)
            for p in runner.group.iterdir()
        }

    before = snapshot()
    with mock.patch.object(subprocess, "Popen") as spawn:
        result = preflight._inspect(runner)
    spawn.assert_not_called()
    assert result["status"] == "unanalysed", "expected a complete snapshot"
    assert snapshot() == before, "control files changed during inspection"
