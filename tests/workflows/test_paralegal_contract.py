"""Exercise the resource inspection without Docker, Cargo or an approved VM."""

from __future__ import annotations

import json
import types
import typing as typ

import pytest

from containers.paralegal import preflight

if typ.TYPE_CHECKING:
    from pathlib import Path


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
    monkeypatch.setattr(preflight, "_managed", lambda: False)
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
    ("host", "environment", "blocked"),
    [
        ("ROHGA.example", {}, True),
        ("candidate", {"RUSTC_WRAPPER": "wrapper"}, True),
        ("candidate", {"RUSTC_WORKSPACE_WRAPPER": "wrapper"}, True),
        ("candidate", {"RUSTC_WRAPPER": "", "RUSTC_WORKSPACE_WRAPPER": ""}, False),
    ],
)
def test_managed_host(
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    environment: dict[str, str],
    *,
    blocked: bool,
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
    blocked : bool
        Whether preflight must refuse this host.
    """
    monkeypatch.setattr(preflight.platform, "node", lambda: host)
    monkeypatch.setattr(preflight, "os", types.SimpleNamespace(getenv=environment.get))
    assert preflight._managed() is blocked, f"expected managed status {blocked}"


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
