"""Tests for seeding mutmut's sandbox with the tracked tree."""

from __future__ import annotations

import os
import sys
import typing as typ

import pytest
from plumbum import local

from workflow_scripts.mutation_seed_tree import seed_tree, tracked_files
from workflow_scripts.mutationpreflight.copy_set import CopyContract
from workflow_scripts.mutationpreflight.sandbox_files import SandboxMaterializer

if typ.TYPE_CHECKING:
    from pathlib import Path

if sys.platform == "win32":
    pytestmark = pytest.mark.skip(reason="mutmut requires a POSIX runtime")


def _checkout(tmp_path: Path) -> Path:
    """Create a git work tree with a script, links and a sandbox directory."""
    root = tmp_path / "project"
    (root / "docs").mkdir(parents=True)
    (root / "mutants").mkdir()
    (root / "mutants/stale.txt").write_text("stale\n", encoding="utf-8")
    (root / "docs/guide.md").write_text("guide\n", encoding="utf-8")
    script = root / "run.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o755)
    os.utime(script, (1_000_000_000, 1_000_000_000))
    (tmp_path / "outside.txt").write_text("outside\n", encoding="utf-8")
    (root / "inside-link").symlink_to("docs/guide.md")
    (root / "outside-link").symlink_to(tmp_path / "outside.txt")
    (root / "untracked.txt").write_text("untracked\n", encoding="utf-8")
    (root / "docs-link").symlink_to("docs", target_is_directory=True)
    git = local["git"]["-C", str(root)]
    git["init", "--quiet"]()
    git[
        "add", "docs", "mutants", "run.sh", "inside-link", "outside-link", "docs-link"
    ]()
    return root


def test_seeded_files_keep_their_times_and_modes(tmp_path: Path) -> None:
    """A copy keeps the source's modification time and executable bit."""
    root = _checkout(tmp_path)
    sandbox = tmp_path / "sandbox"

    seed_tree(root, sandbox)

    copied = sandbox / "run.sh"
    assert copied.stat().st_mtime == 1_000_000_000
    assert os.access(copied, os.X_OK)
    assert (sandbox / "docs/guide.md").read_text(encoding="utf-8") == "guide\n"


def test_only_links_inside_the_tree_are_recreated(tmp_path: Path) -> None:
    """A link leaving the tree becomes a copy, so no write can follow it out."""
    root = _checkout(tmp_path)
    sandbox = tmp_path / "sandbox"

    seed_tree(root, sandbox)

    assert (sandbox / "inside-link").is_symlink()
    assert (sandbox / "docs-link").is_symlink()
    assert (sandbox / "docs-link/guide.md").is_file()
    assert not (sandbox / "outside-link").is_symlink()
    assert (sandbox / "outside-link").read_text(encoding="utf-8") == "outside\n"


def test_untracked_sandbox_and_existing_files_are_left_alone(tmp_path: Path) -> None:
    """Nothing untracked is copied, and a file already there is not replaced."""
    root = _checkout(tmp_path)
    sandbox = tmp_path / "sandbox"
    (sandbox / "docs").mkdir(parents=True)
    (sandbox / "docs/guide.md").write_text("mutated\n", encoding="utf-8")

    seed_tree(root, sandbox)

    assert not (sandbox / "untracked.txt").exists()
    assert not (sandbox / "mutants").exists()
    assert (sandbox / "docs/guide.md").read_text(encoding="utf-8") == "mutated\n"


def test_a_directory_outside_git_seeds_nothing(tmp_path: Path) -> None:
    """Without a work tree there is no tracked list, and nothing is copied."""
    (tmp_path / "file.txt").write_text("x\n", encoding="utf-8")

    assert tracked_files(tmp_path) == []
    assert seed_tree(tmp_path, tmp_path / "mutants") == 0


def test_the_preflight_sandbox_holds_the_tracked_tree(tmp_path: Path) -> None:
    """The materializer seeds beyond the copy contract, and only tracked files."""
    root = _checkout(tmp_path)

    sandbox, problems = SandboxMaterializer().materialize(
        root, CopyContract(paths=(), globs=())
    )

    assert sandbox is not None, problems
    assert (sandbox / "docs/guide.md").is_file()
    assert not (sandbox / "untracked.txt").exists()
    assert SandboxMaterializer().discard(sandbox) is None


def test_a_link_that_leaves_the_tree_and_returns_is_copied(tmp_path: Path) -> None:
    """Recreated as it stands, such a link would dangle in the sandbox."""
    root = tmp_path / "project"
    root.mkdir()
    (root / "data.txt").write_text("data\n", encoding="utf-8")
    (root / "alias").symlink_to("../project/data.txt")
    local["git"]["-C", str(root), "init", "--quiet"]()
    local["git"]["-C", str(root), "add", "data.txt", "alias"]()
    sandbox = root / "mutants"

    seed_tree(root, sandbox)

    assert not (sandbox / "alias").is_symlink()
    assert (sandbox / "alias").read_text(encoding="utf-8") == "data\n"
