"""Shared fixtures for the linux-packages integration tests."""

from __future__ import annotations

import functools
import os
import shutil
import sys
import typing as typ
from pathlib import Path

import pytest
from _packaging_prerequisites import require_package_tools
from _packaging_utils import (
    DEFAULT_CONFIG,
    DEFAULT_TARGET,
    BuildArtefacts,
    PackagingConfig,
    PackagingProject,
    _probe_podman_runtime,
    build_release_artefacts,
    package_project,
    packaging_project,
    packaging_project_scope,
)
from _synthetic_project import SyntheticProject, make_synthetic_project
from plumbum import local

from test_support.packaging_environment import PackagingEnvironment
from test_support.packaging_records import PackagingRequest

IteratorNone = typ.Iterator[None]


@pytest.fixture
def synthetic_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> SyntheticProject:
    """Create a minimal packaging project outside any build system."""
    return make_synthetic_project(tmp_path, monkeypatch)


@pytest.fixture
def uncapture_if_verbose(
    request: pytest.FixtureRequest, capfd: pytest.CaptureFixture[str]
) -> IteratorNone:
    """Disable pytest's output capture when running verbosely."""
    if request.config.get_verbosity() > 0:
        with capfd.disabled():
            yield
    else:
        yield


@pytest.fixture(scope="module")
def packaging_config() -> PackagingConfig:
    """Return static metadata describing the sample project."""
    return DEFAULT_CONFIG


@pytest.fixture(scope="module")
def packaging_target() -> str:
    """Return the target triple used in packaging tests."""
    return DEFAULT_TARGET


@pytest.fixture(scope="module")
def packaging_project_paths() -> typ.Iterator[PackagingProject]:
    """Keep fresh sources alive until dependent build/package children exit.

    Yields
    ------
    PackagingProject
        Cloned sources outside /tmp with one frozen target root. Targets
        outside the owned source scope remain borrowed and are retained.
    """
    base = packaging_project(process_environment=dict(os.environ))
    repository = Path(__file__).resolve().parents[4]
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    parent = repository / "target" / "pytest-integration" / worker
    inherited_target = os.environ.get("CARGO_TARGET_DIR")
    with packaging_project_scope(
        base, parent, inherited_target=inherited_target
    ) as project:
        yield project


@pytest.fixture(scope="module")
def build_artefacts(
    packaging_project_paths: PackagingProject,
    packaging_target: str,
    packaging_config: PackagingConfig,
) -> BuildArtefacts:
    """Build the sample project using explicitly captured child controls.

    Parameters
    ----------
    packaging_project_paths : PackagingProject
        Owned cloned source scope with its frozen Cargo target.
    packaging_target : str
        Target triple used for the integration build.
    packaging_config : PackagingConfig
        Metadata describing the expected build outputs.

    Returns
    -------
    BuildArtefacts
        Built target and generated man page under the frozen target root.
    """
    environment = {
        **{key: str(value) for key, value in local.env.items()},
        **dict(os.environ),
    }
    return build_release_artefacts(
        packaging_project_paths,
        packaging_target,
        environment=environment,
        config=packaging_config,
    )


@pytest.fixture(scope="module")
def packaged_artefacts(
    packaging_project_paths: PackagingProject,
    build_artefacts: BuildArtefacts,
    packaging_config: PackagingConfig,
) -> typ.Mapping[str, Path]:
    """Package the built project for all requested formats."""
    process_environment = dict(os.environ)
    return package_project(
        packaging_project_paths,
        build_artefacts,
        environment=PackagingEnvironment(
            process_environment,
            functools.partial(shutil.which, path=process_environment.get("PATH", "")),
        ),
        request=PackagingRequest(packaging_config, ("deb", "rpm")),
    )


@pytest.fixture(scope="module")
def require_deb_package_tools() -> None:
    """Skip Debian integration work when its optional host tools are unavailable."""
    require_package_tools(
        ("dpkg-deb", "uv"),
        platform=sys.platform,
        find_executable=shutil.which,
        probe_runtime=_probe_podman_runtime,
    )


@pytest.fixture(scope="module")
def require_rpm_package_tools() -> None:
    """Skip RPM integration work when its optional host tools are unavailable."""
    require_package_tools(
        ("uv",),
        platform=sys.platform,
        find_executable=shutil.which,
        probe_runtime=_probe_podman_runtime,
    )
