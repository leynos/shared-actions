#!/usr/bin/env -S uv run --locked --script
# /// script
# requires-python = ">=3.13,<3.14"
# dependencies = ["cyclopts>=3.24,<6"]
# ///
"""Inspect candidate runner limits without starting or approving a workload.

Run `uv run --locked --script containers/paralegal/preflight.py` from the
repository root. Refuse managed hosts and active compiler wrappers before
reading cgroup limits, peak counters, the subtree kill control and dedicated
storage capacities. The diagnostic never launches a builder or analyser.

The JSON report accompanies exit 2 for an infrastructure_error or exit 3
for an unanalysed resource snapshot. Neither outcome grants approval and
the diagnostic never reports success. The adjacent README.md records the
stop. The Dockerfile and probe.sh belong to a later, isolated image build.
"""

import collections.abc as cabc
import dataclasses as dc
import json
import os
import platform
from pathlib import Path

import cyclopts

_GIB = 1024**3
_LIMITS = {
    "cpu.max": "400000 100000",
    "memory.max": str(7 * _GIB),
    "memory.swap.max": "0",
    "pids.max": "512",
}
_STORAGE = {"builder": 36, "work": 16, "reports": 2}


@dc.dataclass(frozen=True, slots=True)
class _Runner:
    """Immutable observation inputs, with no workload or write capability."""

    host: str
    system: tuple[str, str]
    wrappers: tuple[str, str] = dc.field(repr=False)
    group: Path
    root: Path
    volume: cabc.Callable[[Path], tuple[int, int]]


def _inspect_group(group: Path) -> dict[str, str]:
    """Read the parent limits and require peak counters and subtree teardown."""
    names = (*_LIMITS, "memory.peak", "pids.peak", "cgroup.events", "cpu.stat")
    values = {name: (group / name).read_text().strip() for name in names}
    if not (group / "cgroup.kill").is_file():
        msg = "missing cgroup.kill"
        raise ValueError(msg)
    return values


def _check_limits(group: dict[str, str]) -> None:
    """Compare recorded limits with the fixed workload profile."""
    for name, expected in _LIMITS.items():
        if group[name] != expected:
            msg = f"unexpected {name}, expected {expected}"
            raise ValueError(msg)


def _volume(path: Path) -> tuple[int, int]:
    """Return device and total filesystem capacity for a dedicated mount."""
    if path.is_symlink() or not path.is_mount():
        msg = f"expected dedicated mount at {path}"
        raise ValueError(msg)
    stats = os.statvfs(path)
    return path.stat().st_dev, stats.f_blocks * stats.f_frsize


def _inspect_storage(
    root: Path, volume: cabc.Callable[[Path], tuple[int, int]]
) -> dict[str, int]:
    """Reject shared devices and filesystems exceeding the individual budgets."""
    devices = {root.stat().st_dev}
    sizes = {}
    for name, limit in _STORAGE.items():
        device, size = volume(root / name)
        if device in devices or not 0 < size <= limit * _GIB:
            msg = f"shared or out-of-budget volume: {name} ({size} bytes)"
            raise ValueError(msg)
        devices.add(device)
        sizes[name] = size
    return sizes


def _refusal_reason(runner: _Runner) -> str | None:
    """Identify active wrappers independently of the managed hostname."""
    if any(runner.wrappers):
        return "active compiler wrapper"
    if runner.host.split(".")[0].lower() == "rohga":
        return "managed host"
    if runner.system != ("Linux", "x86_64"):
        return "expected Linux amd64"
    return None


def _inspect(runner: _Runner) -> dict[str, object]:
    """Collect observations in order, preserving earlier evidence on failure."""
    evidence: dict[str, object] = {
        "schema": 1,
        "phase": "preflight",
        "platform": list(runner.system),
    }
    if reason := _refusal_reason(runner):
        return {**evidence, "status": "infrastructure_error", "reason": reason}
    try:
        group = _inspect_group(runner.group)
        evidence["cgroup"] = group
        _check_limits(group)
        evidence["capacity_bytes"] = _inspect_storage(runner.root, runner.volume)
    except (OSError, ValueError) as error:
        return {**evidence, "status": "infrastructure_error", "reason": str(error)}
    return {
        **evidence,
        "status": "unanalysed",
        "reason": "resource snapshot only; runner approval outstanding",
    }


def _main(runner: _Runner) -> None:
    """Print a JSON resource observation. Never launch a builder or analyser."""
    evidence = _inspect(runner)
    print(json.dumps(evidence))
    raise SystemExit(3 if evidence["status"] == "unanalysed" else 2)


def _cli(runner: _Runner) -> None:
    """Keep resource inputs private to the launcher, outside CLI arguments."""
    app = cyclopts.App()

    @app.default
    def _report() -> None:
        """Inspect the runner without authorizing a workload."""
        _main(runner)

    app()


if __name__ == "__main__":
    _cli(
        _Runner(
            host=platform.node(),
            system=(platform.system(), platform.machine()),
            wrappers=(
                os.getenv("RUSTC_WRAPPER", ""),
                os.getenv("RUSTC_WORKSPACE_WRAPPER", ""),
            ),
            group=Path("/sys/fs/cgroup/paralegal.slice"),
            root=Path("/srv/paralegal"),
            volume=_volume,
        )
    )
