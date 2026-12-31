"""Decide when a release target needs a container runtime."""

from __future__ import annotations

WINDOWS_TARGET_SUFFIXES = (
    "-pc-windows-msvc",
    "-pc-windows-gnu",
    "-pc-windows-gnullvm",
    "-windows-msvc",
    "-windows-gnu",
    "-windows-gnullvm",
)

BSD_TARGET_SUFFIXES = (
    "unknown-freebsd",
    "unknown-openbsd",
    "unknown-netbsd",
)


def _target_is_windows(target: str) -> bool:
    """Return True if *target* resolves to a Windows triple."""
    normalized = target.strip().lower()
    return normalized.endswith(WINDOWS_TARGET_SUFFIXES)


def should_probe_container(
    host_platform: str, target: str, host_target: str = ""
) -> bool:
    """Determine whether container runtimes should be probed."""
    if host_platform == "win32":
        return not _target_is_windows(target)
    # Building for the host's own native target requires no container runtime.
    return not (host_target and target.strip().lower() == host_target.strip().lower())


def requires_cross_container(target: str, host_target: str) -> bool:
    """Require a container for BSD targets outside the host BSD family."""
    normalized = target.strip().lower()
    host = host_target.strip().lower()
    return any(
        normalized.endswith(suffix) and not host.endswith(suffix)
        for suffix in BSD_TARGET_SUFFIXES
    )
