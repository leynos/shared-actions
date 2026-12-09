"""Guard tests for configuration, staging and source collisions."""

from __future__ import annotations

import os
import sys
import typing as typ

import pytest
from _assertions import assert_packaging_error
from _packaging_utils import packaging_script
from _synthetic_project import TARGET

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _synthetic_project import SyntheticProject

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX permissions and hard links are required",
)


def _run_main_with(
    project: SyntheticProject,
    *,
    config_out: Path,
    man_paths: list[Path] | None = None,
) -> None:
    """Run the packaging CLI with explicit config and man page inputs."""
    packaging_script.main(
        bin_name="toy",
        version="0.1.0",
        target=TARGET,
        formats=["deb"],
        binary_dir=project.root / "target",
        outdir=project.root / "dist",
        config_out=config_out,
        man_paths=man_paths,
    )


def test_main_rejects_config_path_that_is_a_source(
    synthetic_project: SyntheticProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The CLI refuses to overwrite a packaged source with its config."""
    config_path = synthetic_project.root / "dist" / "toy.bash"
    config_path.parent.mkdir(exist_ok=True)
    config_path.write_text("source\n", encoding="utf-8")
    monkeypatch.setenv("INPUT_ADDITIONAL_FILES", f"{config_path}|/usr/share/toy.bash")

    assert_packaging_error(
        lambda: _run_main_with(synthetic_project, config_out=config_path),
        "configuration path",
    )
    assert config_path.read_text(encoding="utf-8") == "source\n", (
        "rejection must not overwrite the source"
    )


def test_main_rejects_hard_linked_config_source(
    synthetic_project: SyntheticProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A config hard link to a source is rejected before writing."""
    source = synthetic_project.root / "dist" / "completion"
    source.parent.mkdir(exist_ok=True)
    source.write_text("source\n", encoding="utf-8")
    config_path = synthetic_project.root / "dist" / "nfpm.yaml"
    os.link(source, config_path)
    monkeypatch.setenv("INPUT_ADDITIONAL_FILES", f"{source}|/usr/share/toy")

    assert_packaging_error(
        lambda: _run_main_with(synthetic_project, config_out=config_path),
        "configuration path",
    )
    assert source.read_text(encoding="utf-8") == "source\n", (
        "rejection must not overwrite the source"
    )


def test_main_rejects_man_stage_output_as_source(
    synthetic_project: SyntheticProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Man-page staging must not overwrite an additional source."""
    man_page = synthetic_project.root / "docs" / "toy.1"
    man_page.parent.mkdir()
    man_page.write_text(".TH toy 1\n", encoding="utf-8")
    staged = synthetic_project.root / "dist" / ".man" / "toy.1.gz"
    staged.parent.mkdir(parents=True)
    staged.write_text("original\n", encoding="utf-8")
    monkeypatch.setenv("INPUT_ADDITIONAL_FILES", f"{staged}|/usr/share/toy.gz")

    assert_packaging_error(
        lambda: _run_main_with(
            synthetic_project,
            config_out=synthetic_project.root / "dist" / "nfpm.yaml",
            man_paths=[man_page],
        ),
        "man-page staging",
    )
    assert staged.read_text(encoding="utf-8") == "original\n", (
        "staging must not overwrite an additional source"
    )


def test_main_rejects_hard_linked_man_stage_source(
    synthetic_project: SyntheticProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hard link to a man staging output is rejected before compression."""
    man_page = synthetic_project.root / "docs" / "toy.1"
    man_page.parent.mkdir()
    man_page.write_text(".TH toy 1\n", encoding="utf-8")
    staged = synthetic_project.root / "dist" / ".man" / "toy.1.gz"
    staged.parent.mkdir(parents=True)
    staged.write_text("original\n", encoding="utf-8")
    alias = synthetic_project.root / "assets" / "completion-alias"
    os.link(staged, alias)
    monkeypatch.setenv("INPUT_ADDITIONAL_FILES", f"{alias}|/usr/share/toy.gz")

    assert_packaging_error(
        lambda: _run_main_with(
            synthetic_project,
            config_out=synthetic_project.root / "dist" / "nfpm.yaml",
            man_paths=[man_page],
        ),
        "man-page staging",
    )
    assert staged.read_text(encoding="utf-8") == "original\n", (
        "staging must not overwrite a hard-linked source"
    )
