"""Shared fixtures for the linux-packages integration tests."""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from _packaging_utils import (
    DEFAULT_CONFIG,
    DEFAULT_TARGET,
    BuildArtefacts,
    PackagingConfig,
    PackagingProject,
    build_release_artefacts,
    clone_packaging_project,
    package_project,
    packaging_project,
)
from _synthetic_project import SyntheticProject, make_synthetic_project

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
def packaging_project_paths(
    tmp_path_factory: pytest.TempPathFactory,
) -> PackagingProject:
    """Resolve filesystem paths required by packaging fixtures."""
    base = packaging_project()
    clone_root = Path(tmp_path_factory.mktemp("packaging-project"))
    return clone_packaging_project(clone_root, base)


@pytest.fixture(scope="module")
def build_artefacts(
    packaging_project_paths: PackagingProject,
    packaging_target: str,
    packaging_config: PackagingConfig,
) -> BuildArtefacts:
    """Ensure the sample project is built for the requested target."""
    return build_release_artefacts(
        packaging_project_paths,
        packaging_target,
        config=packaging_config,
    )


@pytest.fixture(scope="module")
def packaged_artefacts(
    packaging_project_paths: PackagingProject,
    build_artefacts: BuildArtefacts,
    packaging_config: PackagingConfig,
) -> typ.Mapping[str, Path]:
    """Package the built project for all requested formats."""
    return package_project(
        packaging_project_paths,
        build_artefacts,
        config=packaging_config,
        formats=("deb", "rpm"),
    )
