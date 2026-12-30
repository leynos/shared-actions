"""Exercise the resource inspection without Docker, Cargo or an approved VM."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from containers.paralegal import preflight


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Supply synthetic kernel files and separate bounded volumes.

    Parameters
    ----------
    tmp_path : Path
        Real temporary directory containing simulated cgroup files.
    monkeypatch : pytest.MonkeyPatch
        Substitute host identity, resource paths and device capacities.

    Returns
    -------
    Path
        Directory where tests can alter or remove individual kernel files.
    """
    monkeypatch.setattr(preflight.platform, "system", lambda: "Linux")
    monkeypatch.setattr(preflight.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(preflight, "_GROUP", tmp_path)
    monkeypatch.setattr(preflight, "_ROOT", tmp_path)
    monkeypatch.setattr(preflight, "_refusal_reason", lambda: None)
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
    monkeypatch.setattr(preflight, "_volume", lambda path: volumes[path.name])
    return tmp_path


def _result(capsys: pytest.CaptureFixture[str], code: int) -> dict[str, object]:
    """Require the diagnostic to fail closed and produce a single JSON record."""
    with pytest.raises(SystemExit) as caught:
        preflight._main()
    assert caught.value.code == code, f"expected preflight exit {code}"
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(
    ("host", "environment"),
    [
        ("ROHGA.example", {}),
        ("candidate", {"RUSTC_WRAPPER": "wrapper"}),
        ("candidate", {"RUSTC_WORKSPACE_WRAPPER": "wrapper"}),
    ],
)
def test_managed_host(
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    environment: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Check each admission signal without changing the process environment.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Substitute the host name and the module's environment lookup.
    host : str
        Simulated runner name, optionally including a domain.
    environment : dict[str, str]
        Compiler wrapper settings visible to the diagnostic.
    capsys : pytest.CaptureFixture[str]
        Capture the JSON refusal before any kernel inspection.
    """
    monkeypatch.setattr(preflight.platform, "node", lambda: host)
    monkeypatch.setattr(preflight, "os", types.SimpleNamespace(getenv=environment.get))
    result = _result(capsys, 2)
    assert result["status"] == "infrastructure_error", "host was not refused"
    expected = "active compiler wrapper" if environment else "managed host"
    assert result["reason"] == expected, "incorrect refusal reason"
    assert not {"cgroup", "capacity_bytes"} & result.keys(), "unexpected inspection"


@pytest.mark.usefixtures("runner")
def test_snapshot_is_not_approval(capsys: pytest.CaptureFixture[str]) -> None:
    """Even matching counters cannot qualify a runner or a policy.

    Parameters
    ----------
    capsys : pytest.CaptureFixture[str]
        Capture the JSON report for the matching resource profile.
    """
    result = _result(capsys, 3)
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
    ],
)
def test_missing_or_unlimited(
    runner: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    """A missing control or unlimited workload cannot reach the storage check.

    Parameters
    ----------
    runner : Path
        Directory containing the simulated cgroup controls.
    capsys : pytest.CaptureFixture[str]
        Capture the report after the control fails.
    name : str
        Control to remove or set to an unlimited value.
    """
    if name.endswith(".max"):
        (runner / name).write_text("max")
    else:
        (runner / name).unlink()
    result = _result(capsys, 2)
    assert result["status"] == "infrastructure_error", f"expected rejection of {name}"
    assert name in str(result["reason"]), f"missing diagnostic for {name}"
    assert "capacity_bytes" not in result, "storage checked after cgroup failure"


@pytest.mark.usefixtures("runner")
@pytest.mark.parametrize(
    ("builder", "rejected"),
    [((-2, 36 << 30), "work"), ((-1, (36 << 30) + 1), "builder")],
)
def test_shared_or_oversized_storage(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    builder: tuple[int, int],
    rejected: str,
) -> None:
    """Change only the builder observation to isolate each storage failure.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Substitute one observation while retaining the other fixture volumes.
    capsys : pytest.CaptureFixture[str]
        Capture the report for the rejected storage layout.
    builder : tuple[int, int]
        Device number and capacity in bytes for the builder filesystem.
    rejected : str
        First volume that should expose the collision or excessive capacity.
    """
    original = preflight._volume

    def observe(path: Path) -> tuple[int, int]:
        """Retain the fixture devices and limits for work and reports."""
        return builder if path.name == "builder" else original(path)

    monkeypatch.setattr(preflight, "_volume", observe)
    result = _result(capsys, 2)
    reason = str(result["reason"])
    assert f"volume: {rejected} " in reason, f"expected rejection of {rejected}"
    assert "cgroup" in result, "missing earlier cgroup observations"


def test_empty_wrappers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat empty wrapper variables as inactive.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Provide isolated host and environment observations.
    """
    monkeypatch.setattr(preflight.platform, "node", lambda: "candidate")
    monkeypatch.setattr(preflight, "os", types.SimpleNamespace(getenv=lambda name: ""))
    assert preflight._refusal_reason() is None, "empty wrappers must be inactive"


@pytest.mark.usefixtures("runner")
def test_wrong_platform(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject a non-Linux host before reading kernel controls.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Substitute an unsupported operating system.
    capsys : pytest.CaptureFixture[str]
        Capture the platform failure.
    """
    monkeypatch.setattr(preflight.platform, "system", lambda: "Darwin")
    result = _result(capsys, 2)
    assert "Linux amd64" in str(result["reason"]), "missing platform diagnostic"


def test_incorrect_cpu_limit(runner: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Reject a finite CPU quota that differs from the agreed profile.

    Parameters
    ----------
    runner : Path
        Simulated controls for the candidate runner.
    capsys : pytest.CaptureFixture[str]
        Capture the rejected control.
    """
    (runner / "cpu.max").write_text("200000 100000")
    result = _result(capsys, 2)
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
def test_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject a symlink even when its target is a real mount.

    Parameters
    ----------
    tmp_path : Path
        Directory for the disposable link.
    monkeypatch : pytest.MonkeyPatch
        Make the mount check succeed independently of symlink detection.
    """
    link = tmp_path / "builder"
    link.symlink_to("/", target_is_directory=True)
    monkeypatch.setattr(Path, "is_mount", lambda self: True)
    with pytest.raises(ValueError, match="dedicated mount"):
        preflight._volume(link)
