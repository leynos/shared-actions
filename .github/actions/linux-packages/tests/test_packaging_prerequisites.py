"""Check deferred optional capability decisions used by package fixtures.

The fixture boundary delegates to _packaging_prerequisites and retains
test_support.polythene_support probe diagnostics when integration is skipped.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest import mock

import _packaging_utils as pkg_utils
import pytest
from _packaging_prerequisites import require_package_tools
from plumbum.commands.processes import ProcessExecutionError, ProcessTimedOut

from test_support import polythene_support
from test_support.polythene_support import PodmanProbeResult, PodmanProbeState


def test_windows_skips_before_discovery_or_probe() -> None:
    """Native Windows collection defers every capability side effect."""
    discover = mock.Mock()
    probe = mock.Mock()
    with pytest.raises(pytest.skip.Exception, match="requires POSIX"):
        require_package_tools(
            ("uv",),
            platform="win32",
            find_executable=discover,
            probe_runtime=probe,
        )
    discover.assert_not_called()
    probe.assert_not_called()


def test_missing_host_tool_skips_without_probing_runtime() -> None:
    """A missing host tool has its own reason and does not launch Podman."""
    probe = mock.Mock()
    with pytest.raises(pytest.skip.Exception, match="requires uv"):
        require_package_tools(
            ("uv",),
            platform="linux",
            find_executable=mock.Mock(return_value=None),
            probe_runtime=probe,
        )
    probe.assert_not_called()


@pytest.mark.parametrize(
    "result",
    [
        PodmanProbeResult(PodmanProbeState.ABSENT),
        PodmanProbeResult(PodmanProbeState.NONZERO, exit_code=125),
        PodmanProbeResult(PodmanProbeState.FAILED, cause=OSError("broken socket")),
        PodmanProbeResult(
            PodmanProbeState.FAILED,
            cause=ProcessExecutionError(("podman",), 1, "", "cannot connect"),
        ),
        PodmanProbeResult(
            PodmanProbeState.FAILED,
            cause=ProcessTimedOut("timed out", ["podman"]),
        ),
    ],
    ids=["absent", "nonzero", "os-error", "process-error", "timeout"],
)
def test_skip_keeps_the_probe_diagnostic(result: PodmanProbeResult) -> None:
    """Unavailable runtime skips retain each explicit probe outcome.

    Parameters
    ----------
    result : PodmanProbeResult
        Captured absent, nonzero or failed probe result supplied by the fixture.
    """
    probe = mock.Mock(return_value=result)
    with pytest.raises(pytest.skip.Exception) as raised:
        require_package_tools(
            ("uv",),
            platform="linux",
            find_executable=mock.Mock(return_value="/bin/uv"),
            probe_runtime=probe,
        )
    assert str(raised.value) == result.diagnostic, "Keep the complete skip reason"
    probe.assert_called_once_with()


def test_available_runtime_allows_the_optional_integration() -> None:
    """Only a successful probe permits the package fixture to continue."""
    probe = mock.Mock(
        return_value=PodmanProbeResult(PodmanProbeState.AVAILABLE, exit_code=0)
    )
    require_package_tools(
        ("uv",),
        platform="linux",
        find_executable=mock.Mock(return_value="/bin/uv"),
        probe_runtime=probe,
    )
    probe.assert_called_once_with()


def test_packaging_helper_import_does_not_probe_podman(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Importing the composition helper does not execute its optional probe.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Replace the probe with a callback that fails if the import reaches it.
    """
    probe = mock.Mock(side_effect=AssertionError("Probe must wait for a fixture"))
    monkeypatch.setattr(polythene_support, "probe_podman", probe)
    spec = importlib.util.spec_from_file_location(
        "_deferred_packaging_utils", Path(pkg_utils.__file__)
    )
    assert spec is not None, "A module spec must exist"
    assert spec.loader is not None, "The module must be loadable"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    probe.assert_not_called()
