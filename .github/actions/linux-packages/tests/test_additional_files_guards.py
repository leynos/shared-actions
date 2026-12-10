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
    additional_files: list[str] | None = None,
) -> None:
    """Run the packaging CLI with explicit config, man page and file inputs."""
    additional_value = None if additional_files is None else "\n".join(additional_files)
    packaging_script.main(
        bin_name="toy",
        version="0.1.0",
        target=TARGET,
        formats=["deb"],
        binary_dir=project.root / "target",
        outdir=project.root / "dist",
        config_out=config_out,
        man_paths=man_paths,
        additional_files=additional_value,
    )


def test_main_rejects_config_path_that_is_a_source(
    synthetic_project: SyntheticProject,
) -> None:
    """The CLI refuses to overwrite a packaged source with its config."""
    config_path = synthetic_project.root / "dist" / "toy.bash"
    config_path.parent.mkdir(exist_ok=True)
    config_path.write_text("source\n", encoding="utf-8")
    spec = f"{config_path}|/usr/share/toy.bash"

    assert_packaging_error(
        lambda: _run_main_with(
            synthetic_project, config_out=config_path, additional_files=[spec]
        ),
        "configuration path",
    )
    assert config_path.read_text(encoding="utf-8") == "source\n", (
        "rejection must not overwrite the source"
    )


def test_main_rejects_hard_linked_config_source(
    synthetic_project: SyntheticProject,
) -> None:
    """A config hard link to a source is rejected before writing."""
    source = synthetic_project.root / "dist" / "completion"
    source.parent.mkdir(exist_ok=True)
    source.write_text("source\n", encoding="utf-8")
    config_path = synthetic_project.root / "dist" / "nfpm.yaml"
    os.link(source, config_path)
    spec = f"{source}|/usr/share/toy"

    assert_packaging_error(
        lambda: _run_main_with(
            synthetic_project, config_out=config_path, additional_files=[spec]
        ),
        "configuration path",
    )
    assert source.read_text(encoding="utf-8") == "source\n", (
        "rejection must not overwrite the source"
    )


def test_main_rejects_source_that_is_a_package_output(
    synthetic_project: SyntheticProject,
) -> None:
    """A source at a would-be package path is rejected before nFPM runs."""
    outdir = synthetic_project.root / "dist"
    outdir.mkdir(exist_ok=True)
    source = outdir / "toy_0.1.0_amd64.deb"
    source.write_text("previous package\n", encoding="utf-8")
    spec = f"{source}|/usr/share/previous.deb"

    assert_packaging_error(
        lambda: _run_main_with(
            synthetic_project,
            config_out=outdir / "nfpm.yaml",
            additional_files=[spec],
        ),
        "package output",
    )
    assert source.read_text(encoding="utf-8") == "previous package\n", (
        "rejection must not truncate the package output source"
    )


def test_main_accepts_non_package_file_in_outdir(
    synthetic_project: SyntheticProject,
) -> None:
    """A non-package file under outdir remains a valid source."""
    outdir = synthetic_project.root / "dist"
    outdir.mkdir(exist_ok=True)
    source = outdir / "toy.bash"
    source.write_text("completion\n", encoding="utf-8")
    contents = [
        {
            "src": source.as_posix(),
            "dst": "/usr/share/toy.bash",
            "file_info": {"mode": "0644"},
        }
    ]

    packaging_script._ensure_outputs_not_sources(outdir, ["deb"], contents)

    assert source.read_text(encoding="utf-8") == "completion\n", (
        "the guard must not modify non-package sources"
    )


def _assert_man_stage_source_rejected(
    project: SyntheticProject, *, hard_link: bool
) -> None:
    """Assert man staging refuses to overwrite the additional source."""
    man_page = project.root / "docs" / "toy.1"
    man_page.parent.mkdir()
    man_page.write_text(".TH toy 1\n", encoding="utf-8")
    staged = project.root / "dist" / ".man" / "toy.1.gz"
    staged.parent.mkdir(parents=True)
    staged.write_text("original\n", encoding="utf-8")
    source = staged
    if hard_link:
        source = project.root / "assets" / "completion-alias"
        os.link(staged, source)
    spec = f"{source}|/usr/share/toy.gz"

    assert_packaging_error(
        lambda: _run_main_with(
            project,
            config_out=project.root / "dist" / "nfpm.yaml",
            man_paths=[man_page],
            additional_files=[spec],
        ),
        "man-page staging",
    )
    assert staged.read_text(encoding="utf-8") == "original\n", (
        "staging must not overwrite the additional source"
    )


def test_main_rejects_man_stage_output_as_source(
    synthetic_project: SyntheticProject,
) -> None:
    """Man-page staging must not overwrite an additional source."""
    _assert_man_stage_source_rejected(synthetic_project, hard_link=False)


def test_main_rejects_hard_linked_man_stage_source(
    synthetic_project: SyntheticProject,
) -> None:
    """A hard link to a man staging output is rejected before compression."""
    _assert_man_stage_source_rejected(synthetic_project, hard_link=True)
