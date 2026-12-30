"""Check host-aware target discovery without probing local build tools."""

from __future__ import annotations

import dataclasses as dc
import sys
import typing as typ

import _smoke_support
import pytest
from _smoke_support import (
    HOST_TARGET,
    _available_targets,
    _param_for_target,
    _windows_cross_targets,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


@dc.dataclass(frozen=True, slots=True)
class _DiscoveryCase:
    """Platform probes and expected host-first discovery for one scenario."""

    platform: str
    linux_cross: bool
    windows_targets: tuple[str, ...]
    expected: tuple[str, ...]


def test_linux_collection_never_probes_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    """Workers must collect identical targets even when Podman times out."""
    host = "x86_64-unknown-linux-gnu"
    cross = "aarch64-unknown-linux-gnu"
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(_smoke_support, "HOST_TARGET", host)
    monkeypatch.setattr(_smoke_support, "runtime_available", pytest.fail)
    assert _available_targets() == [host, cross], "defer runtime checks until execution"
    monkeypatch.setattr(_smoke_support, "HOST_TARGET", cross)
    assert _available_targets() == [cross], "collect the native target only once"


@pytest.mark.parametrize(
    "case",
    [
        _DiscoveryCase(
            platform="linux", linux_cross=False, windows_targets=(), expected=("host",)
        ),
        _DiscoveryCase(
            platform="linux",
            linux_cross=True,
            windows_targets=(),
            expected=("host", "aarch64-unknown-linux-gnu"),
        ),
        _DiscoveryCase(
            platform="win32",
            linux_cross=False,
            windows_targets=("x86_64-pc-windows-gnu",),
            expected=("host", "x86_64-pc-windows-gnu"),
        ),
    ],
    ids=["linux-host-only", "linux-cross", "windows-target"],
)
def test_available_targets_keeps_host_first_order(
    monkeypatch: pytest.MonkeyPatch, case: _DiscoveryCase
) -> None:
    """Host leads while the selected platform's supported cross targets follow.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Replace platform and capability probes for this discovery-only case.
    case : _DiscoveryCase
        Platform, controlled probe results and expected host-first ordering.
    """
    monkeypatch.setattr(sys, "platform", case.platform)
    monkeypatch.setattr(
        "_smoke_support._supports_linux_cross", lambda: case.linux_cross
    )
    monkeypatch.setattr(
        "_smoke_support._windows_cross_targets", lambda: list(case.windows_targets)
    )
    expected_targets = [
        HOST_TARGET if item == "host" else item for item in case.expected
    ]
    actual = _available_targets()
    assert actual == expected_targets, (
        "available build targets must retain host-first platform selection"
    )


_HOST_LINUX_TARGET = "x86_64-unknown-linux-gnu"
_NON_HOST_LINUX_TARGET = "aarch64-unknown-linux-gnu"


@pytest.mark.parametrize(
    ("target", "expected_mark"),
    [
        pytest.param(_HOST_LINUX_TARGET, "none", id="host"),
        pytest.param(_NON_HOST_LINUX_TARGET, "linux", id="linux-cross"),
        pytest.param("x86_64-pc-windows-gnu", "windows-known-failure", id="windows"),
    ],
)
def test_target_params_mark_cross_platform_cases(
    monkeypatch: pytest.MonkeyPatch, target: str, expected_mark: str
) -> None:
    """Only cross builds receive their required platform marks.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Pin the discovery host to Linux so the host case is portable.
    target : str
        Host, non-host Linux, or Windows triple passed to the parameterizer.
    expected_mark : str
        Select no mark, Linux-only, or the known Windows failure marks.
    """
    monkeypatch.setattr(_smoke_support, "HOST_TARGET", _HOST_LINUX_TARGET)
    parameter = _param_for_target(target)
    mark_names = {mark.name for mark in parameter.marks}
    expected = {
        "none": set(),
        "linux": {"skipif"},
        "windows-known-failure": {"skipif", "xfail"},
    }[expected_mark]
    assert mark_names == expected, (
        "target parametrization must apply only the platform-specific marks"
    )


@pytest.mark.parametrize(
    ("available_tools", "expected"),
    [
        (set(), []),
        ({"x86_64-w64-mingw32-gcc"}, ["x86_64-pc-windows-gnu"]),
        ({"aarch64-w64-mingw32-gcc"}, ["aarch64-pc-windows-gnu"]),
        ({"zig"}, ["x86_64-pc-windows-gnu", "aarch64-pc-windows-gnu"]),
    ],
    ids=["no-tools", "x86-linker", "aarch64-linker", "zig-both-targets"],
)
def test_windows_targets_follow_available_linkers(
    monkeypatch: pytest.MonkeyPatch,
    available_tools: set[str],
    expected: list[str],
) -> None:
    """Select Windows targets from installed linker or Zig capability.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Replace executable lookup so the helper does not inspect the host.
    available_tools : set[str]
        Tool names reported as installed by the controlled lookup.
    expected : list[str]
        Windows triples selected in x86_64 then aarch64 order.
    """
    monkeypatch.setattr(
        _smoke_support.shutil,
        "which",
        lambda name: name if name in available_tools else None,
    )
    assert _windows_cross_targets() == expected, (
        "Windows target discovery must match available linker support"
    )


@dc.dataclass(frozen=True, slots=True)
class _RuntimeCase:
    """Native/cross classification and the first available container runtime."""

    platform: str
    target: str
    available: str | None
    missing: bool
    probes: tuple[str, ...]


@pytest.mark.parametrize(
    "case",
    [
        _RuntimeCase(
            platform="win32", target="cross", available=None, missing=False, probes=()
        ),
        _RuntimeCase(
            platform="linux", target="host", available=None, missing=False, probes=()
        ),
        _RuntimeCase(
            platform="linux",
            target="cross",
            available="docker",
            missing=False,
            probes=("docker",),
        ),
        _RuntimeCase(
            platform="linux",
            target="cross",
            available="podman",
            missing=False,
            probes=("docker", "podman"),
        ),
        _RuntimeCase(
            platform="linux",
            target="cross",
            available=None,
            missing=True,
            probes=("docker", "podman"),
        ),
    ],
    ids=["windows-no-probe", "host-no-probe", "docker", "podman", "no-runtime"],
)
def test_cross_runtime_probe_preserves_native_guards_and_fallback_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: _RuntimeCase
) -> None:
    """Native cases skip probes and cross builds try Docker before Podman.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Replace platform and runtime availability with controlled observations.
    tmp_path : Path
        Working directory expected by each runtime probe, with no build launched.
    case : _RuntimeCase
        Target classification, available runtime and expected probe sequence.
    """
    observed: list[str] = []

    def available(runtime: str, *, cwd: Path) -> bool:
        """Record availability checks without invoking a container engine."""
        assert cwd == tmp_path, "Runtime probes must retain the build working directory"
        observed.append(runtime)
        return runtime == case.available

    monkeypatch.setattr(sys, "platform", case.platform)
    monkeypatch.setattr(_smoke_support, "HOST_TARGET", "host")
    monkeypatch.setattr(_smoke_support, "runtime_available", available)
    actual = _smoke_support._cross_build_runtime_missing(case.target, tmp_path)
    assert actual is case.missing, "Runtime requirements must preserve native guards"
    assert observed == list(case.probes), (
        "Probe order must preserve Docker-first fallback"
    )
