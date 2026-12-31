"""Tests for stage-release-artefacts path resolution."""

from __future__ import annotations

import typing as typ

from stage_common.resolution import match_candidate_path

if typ.TYPE_CHECKING:
    from pathlib import Path


class TestMatchCandidatePath:
    """Tests for the match_candidate_path function."""

    def test_matches_direct_path(self, tmp_path: Path) -> None:
        """Matches a direct file path."""
        target = tmp_path / "myapp"
        target.write_text("binary", encoding="utf-8")

        result = match_candidate_path(tmp_path, "myapp")

        assert result == target

    def test_matches_glob_pattern(self, tmp_path: Path) -> None:
        """Matches a glob pattern."""
        subdir = tmp_path / "dist"
        subdir.mkdir()
        target = subdir / "myapp.bin"
        target.write_text("binary", encoding="utf-8")

        result = match_candidate_path(tmp_path, "dist/*.bin")

        assert result == target

    def test_literal_wins_over_character_class(self, tmp_path: Path) -> None:
        """Prefer the literal module even when the pattern also matches a file."""
        target = tmp_path / "[1]" / "module.psm1"
        target.parent.mkdir()
        target.write_text("module", encoding="utf-8")

        alternative = tmp_path / "1" / "module.psm1"
        alternative.parent.mkdir()
        alternative.write_text("alternative", encoding="utf-8")

        result = match_candidate_path(tmp_path, "[1]/module.psm1")

        assert result == target

        target.unlink()
        assert match_candidate_path(tmp_path, "[1]/module.psm1") == alternative

    def test_returns_none_for_no_match(self, tmp_path: Path) -> None:
        """Returns None when no file matches."""
        result = match_candidate_path(tmp_path, "nonexistent")
        assert result is None
