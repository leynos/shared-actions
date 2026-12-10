"""Tests for planning and staging man pages."""

from __future__ import annotations

import gzip
import sys
import typing as typ

import pytest
from man_pages import plan_man_pages, stage_man_pages
from packaging_errors import PackagingError

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _synthetic_project import SyntheticProject

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX paths are required",
)


def _man_page(project: SyntheticProject) -> Path:
    """Return an existing man page source for *project*."""
    man_page = project.root / "docs" / "toy.1"
    man_page.parent.mkdir()
    man_page.write_text(".TH toy 1\n", encoding="utf-8")
    return man_page


def test_plan_man_pages_does_not_write(
    synthetic_project: SyntheticProject, tmp_path: Path
) -> None:
    """Planning returns staged paths without creating anything."""
    stage = tmp_path / "stage"

    plans = plan_man_pages([_man_page(synthetic_project)], "1", stage)

    assert plans[0].staged == stage / "toy.1.gz", "unexpected staged path"
    assert not stage.exists(), "planning must not create the staging directory"


def test_plan_man_pages_rejects_missing_source(tmp_path: Path) -> None:
    """A missing man page raises PackagingError rather than exiting."""
    with pytest.raises(PackagingError, match="man page not found"):
        plan_man_pages([tmp_path / "missing.1"], "1", tmp_path / "stage")


def test_stage_man_pages_writes_expected_gzip(
    synthetic_project: SyntheticProject, tmp_path: Path
) -> None:
    """Staging writes only the planned gzip path and returns its entry."""
    stage = tmp_path / "stage"
    source = _man_page(synthetic_project)
    plans = plan_man_pages([source], "1", stage)

    entries = stage_man_pages(plans)

    assert plans[0].staged.is_file(), "staged man page should exist"
    with gzip.open(plans[0].staged, "rb") as staged:
        assert staged.read() == source.read_bytes(), (
            "staged manual should decompress to the source bytes"
        )
    assert [path.name for path in stage.iterdir()] == ["toy.1.gz"], (
        "staging should write only the planned gzip"
    )
    assert entries == [
        {
            "src": plans[0].staged.as_posix(),
            "dst": "/usr/share/man/man1/toy.1.gz",
            "file_info": {"mode": "0644"},
        }
    ], "staging should return the planned entry"
