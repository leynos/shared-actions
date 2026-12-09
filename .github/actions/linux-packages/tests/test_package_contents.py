"""Tests that package-content planning performs no writes."""

from __future__ import annotations

import sys
import typing as typ

import additional_files as additional_script
import pytest
from package_contents import PackageContentsSpec, plan_package_contents

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _synthetic_project import SyntheticProject

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX paths and permissions are required",
)


def _snapshot(root: Path) -> list[tuple[str, int, int]]:
    """Return path, size and mtime for every regular file below *root*."""
    return [
        (
            path.relative_to(root).as_posix(),
            path.stat().st_size,
            path.stat().st_mtime_ns,
        )
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.is_symlink()
    ]


def _spec(project: SyntheticProject, stage: Path) -> PackageContentsSpec:
    """Return a spec with one resolved additional file and no man pages."""
    sources = additional_script.resolve_additional_sources(
        [f"{project.completion}|/usr/share/toy.bash"]
    )
    return PackageContentsSpec(
        bin_path=project.binary,
        bin_name="toy",
        package_name="toy",
        licence_path=None,
        man_sources=[],
        man_section="1",
        man_stage=stage,
        additional_files=sources,
    )


def test_plan_package_contents_does_not_write(
    synthetic_project: SyntheticProject, tmp_path: Path
) -> None:
    """Planning leaves the project and staging directory untouched."""
    stage = tmp_path / "stage"
    spec = _spec(synthetic_project, stage)
    before = _snapshot(synthetic_project.root)

    plan_package_contents(spec)

    assert _snapshot(synthetic_project.root) == before, (
        "planning must not modify project files"
    )
    assert not stage.exists(), "planning must not create the staging directory"


def test_build_additional_entries_does_not_write(
    synthetic_project: SyntheticProject, tmp_path: Path
) -> None:
    """Building entries from resolved sources performs no writes."""
    stage = tmp_path / "stage"
    spec = _spec(synthetic_project, stage)
    before = _snapshot(synthetic_project.root)

    entries = additional_script.build_additional_entries(
        spec.additional_files, reserved_destinations=["/usr/bin/toy"]
    )

    assert entries, "expected an additional entry"
    assert _snapshot(synthetic_project.root) == before, (
        "building entries must not write to the project"
    )
