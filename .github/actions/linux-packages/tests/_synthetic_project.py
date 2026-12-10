"""Synthetic packaging project shared by the linux-packages tests."""

from __future__ import annotations

import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import pytest

TARGET = "x86_64-unknown-linux-gnu"
COMPLETION_DESTINATION = "/usr/share/bash-completion/completions/toy"
PACKAGE_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "package.py"


class SyntheticProject(typ.NamedTuple):
    """Paths in a minimal packaging project that needs no Rust build.

    Attributes
    ----------
    root : Path
        Project root, also the working directory after the fixture runs.
    binary : Path
        Executable binary at the target release path.
    completion : Path
        Bash completion source with mode ``0o640``.
    missing : Path
        Path that is never created, used for missing-source cases.
    broken_link : Path
        Symlink to ``missing``, which stays dangling.
    """

    root: Path
    binary: Path
    completion: Path
    missing: Path
    broken_link: Path


def make_synthetic_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> SyntheticProject:
    """Create a project with an executable binary and a completion file.

    Parameters
    ----------
    tmp_path : Path
        Temporary directory that receives the project tree.
    monkeypatch : pytest.MonkeyPatch
        Patch object used to change the working directory to the project root.

    Returns
    -------
    SyntheticProject
        Paths in the created project, including a dangling symlink used to
        test broken-source rejection.
    """
    root = tmp_path / "project"
    release = root / "target" / TARGET / "release"
    release.mkdir(parents=True)
    binary = release / "toy"
    binary.write_text("#!/bin/sh\nprintf 'toy\\n'\n", encoding="utf-8")
    binary.chmod(0o755)
    completion = root / "assets" / "toy.bash"
    completion.parent.mkdir()
    completion.write_text("# bash completion for toy\n", encoding="utf-8")
    completion.chmod(0o640)
    missing = completion.parent / "missing.bash"
    broken_link = completion.parent / "broken.bash"
    broken_link.symlink_to(missing)
    monkeypatch.chdir(root)
    return SyntheticProject(
        root=root,
        binary=binary,
        completion=completion,
        missing=missing,
        broken_link=broken_link,
    )


__all__ = [
    "COMPLETION_DESTINATION",
    "PACKAGE_SCRIPT",
    "TARGET",
    "SyntheticProject",
    "make_synthetic_project",
]
