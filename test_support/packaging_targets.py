"""Preserve packaging helper imports for action-local fixture facades.

Re-export source lifetimes from ``packaging_lifecycle``, man-page discovery from
``packaging_manpages``, package outputs from ``packaging_outputs``, path rules
from ``packaging_paths``, metadata from ``packaging_records``, and shared locks
from ``packaging_toolchain``. Keep these ``test_support`` names stable for the
linux-packages and rust-build-release test callers.
"""

from __future__ import annotations

from test_support.packaging_lifecycle import (
    _build_child_environment as _build_child_environment,
)
from test_support.packaging_lifecycle import (
    _packaging_project as _packaging_project,
)
from test_support.packaging_lifecycle import (
    clone_packaging_project as clone_packaging_project,
)
from test_support.packaging_lifecycle import (
    packaging_project_scope as packaging_project_scope,
)
from test_support.packaging_manpages import _resolve_man_page as _resolve_man_page
from test_support.packaging_outputs import (
    _built_binary_path as _built_binary_path,
)
from test_support.packaging_outputs import (
    _normalized_package_formats as _normalized_package_formats,
)
from test_support.packaging_outputs import (
    _packaged_outputs as _packaged_outputs,
)
from test_support.packaging_outputs import (
    _PackageMatcher as _PackageMatcher,
)
from test_support.packaging_outputs import (
    _project_target_root as _project_target_root,
)
from test_support.packaging_outputs import (
    _remove_previous_packages as _remove_previous_packages,
)
from test_support.packaging_paths import (
    _effective_target_root as _effective_target_root,
)
from test_support.packaging_paths import (
    _reject_drive_relative_target as _reject_drive_relative_target,
)
from test_support.packaging_paths import (
    _validate_owned_parent as _validate_owned_parent,
)
from test_support.packaging_paths import (
    _validate_target_root as _validate_target_root,
)
from test_support.packaging_records import (
    DEFAULT_CONFIG as DEFAULT_CONFIG,
)
from test_support.packaging_records import (
    DEFAULT_TARGET as DEFAULT_TARGET,
)
from test_support.packaging_records import (
    BuildArtefacts as BuildArtefacts,
)
from test_support.packaging_records import (
    Command as Command,
)
from test_support.packaging_records import (
    PackagingConfig as PackagingConfig,
)
from test_support.packaging_records import (
    PackagingProject as PackagingProject,
)
from test_support.packaging_toolchain import (
    _toolchain_install_lock as _toolchain_install_lock,
)

__all__ = [
    "DEFAULT_CONFIG",
    "DEFAULT_TARGET",
    "BuildArtefacts",
    "PackagingConfig",
    "PackagingProject",
    "clone_packaging_project",
    "packaging_project_scope",
]
