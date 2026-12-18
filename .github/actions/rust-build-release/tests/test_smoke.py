"""Retain the former smoke-test helper imports from ``_smoke_support``.

Keep the legacy ``test_smoke`` import path available for suite consumers.
The current ``test_smoke_builds``, ``test_smoke_discovery`` and
``test_smoke_packaging_scopes`` modules import ``_smoke_support`` directly.
"""

from __future__ import annotations

from _smoke_support import (
    BASE_PROJECT,
    HOST_TARGET,
    SRC_DIR,
    TARGET_PARAMS,
    TOOLCHAIN_VERSION,
    _available_targets,
    _cross_build_runtime_missing,
    _has_container_runtime,
    _windows_aarch64_gnu_linker_missing,
    _windows_cross_targets,
    run_script,
    runtime_available,
    runtime_module,
)

__all__ = [
    "BASE_PROJECT",
    "HOST_TARGET",
    "SRC_DIR",
    "TARGET_PARAMS",
    "TOOLCHAIN_VERSION",
    "_available_targets",
    "_cross_build_runtime_missing",
    "_has_container_runtime",
    "_windows_aarch64_gnu_linker_missing",
    "_windows_cross_targets",
    "run_script",
    "runtime_available",
    "runtime_module",
]
