"""Apply optional packaging capability decisions at the pytest fixture boundary.

The package fixtures supply host discovery and the deferred Podman probe.
Importing this helper performs no executable lookup or process execution.
"""

from __future__ import annotations

import typing as typ

import pytest

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from test_support.polythene_support import PodmanProbeResult


def require_package_tools(
    required_tools: tuple[str, ...],
    *,
    platform: str,
    find_executable: cabc.Callable[[str], str | None],
    probe_runtime: cabc.Callable[[], PodmanProbeResult],
) -> None:
    """Skip optional package integration while retaining the capability reason.

    Parameters
    ----------
    required_tools : tuple[str, ...]
        Host executables needed by the selected package format.
    platform : str
        Captured platform identifier; native Windows lacks these POSIX fixtures.
    find_executable : Callable[[str], str or None]
        Executable lookup supplied by the fixture composition root.
    probe_runtime : Callable[[], PodmanProbeResult]
        Deferred external Podman probe, called only after host checks pass.

    Raises
    ------
    pytest.skip.Exception
        Unsupported platform, missing tools or an unavailable Podman result.
        The reason retains the probe's status or failure diagnostic.
    Exception
        Unexpected discovery and probe exceptions propagate.
    """
    if platform == "win32":
        pytest.skip("Package integration requires POSIX host tools")
    missing = [tool for tool in required_tools if find_executable(tool) is None]
    if missing:
        pytest.skip("Package integration requires " + ", ".join(missing))
    result = probe_runtime()
    if not result.available:
        pytest.skip(result.diagnostic)
