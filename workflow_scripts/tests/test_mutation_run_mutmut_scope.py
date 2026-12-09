"""Scope loading and module-glob translation tests for the mutmut runner."""

from __future__ import annotations

import typing as typ

import pytest

from workflow_scripts import mutation_run_mutmut as run_mutmut
from workflow_scripts.tests.mutation_run_mutmut_cases import (
    INVALID_MUTMUT_SCOPE_CASES,
    InvalidMutmutScopeCase,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


class TestFilesToModuleGlobs:
    """Translation of changed files into mutant-name globs."""

    def test_src_layout_files_map_to_module_globs(self) -> None:
        """``src/pkg/mod.py`` becomes ``pkg.mod.*``."""
        globs = run_mutmut.files_to_module_globs(
            "src/mypkg/calc.py src/mypkg/io.py",
            "src/",
            run_mutmut.MutmutScope(source_paths=("src/",)),
        )
        assert globs == ["mypkg.calc.*", "mypkg.io.*"], (
            "src-layout files should translate to module globs"
        )

    def test_init_maps_to_package_and_duplicates_collapse(self) -> None:
        """``__init__.py`` maps to its package; duplicates are dropped."""
        globs = run_mutmut.files_to_module_globs(
            "src/mypkg/__init__.py src/mypkg/__init__.py",
            "src/",
            run_mutmut.MutmutScope(source_paths=("src/",)),
        )
        assert globs == ["mypkg.*"], (
            "__init__.py should map to its package glob with duplicates collapsed"
        )

    @pytest.mark.parametrize(
        "path",
        [
            "src/pkg/conftest.py",
            "src/pkg/test_calc.py",
            "src/pkg/calc_test.py",
            "src/pkg/tests/helper.py",
            "src/pkg/test/helper.py",
        ],
    )
    def test_conventional_test_files_are_not_mutable(self, path: str) -> None:
        """Conventional test modules are excluded inside source paths."""
        scope = run_mutmut.MutmutScope(source_paths=("src/",))

        assert run_mutmut.files_to_module_globs(path, "src/", scope) == [], (
            f"conventional test path {path} must not produce a mutant glob"
        )

    def test_non_python_and_bare_prefix_are_ignored(self) -> None:
        """Non-Python paths and empty translations produce nothing."""
        scope = run_mutmut.MutmutScope(source_paths=("src/",))
        assert run_mutmut.files_to_module_globs("README.md src/", "src/", scope) == (
            []
        ), "non-Python paths and bare prefixes should produce no globs"

    @pytest.mark.parametrize(
        ("files", "scope", "expected_globs", "reason"),
        [
            pytest.param(
                "tests/test_calc.py",
                run_mutmut.MutmutScope(source_paths=("src/",)),
                [],
                "files outside source_paths must not reach mutmut",
                id="outside-source-paths",
            ),
            pytest.param(
                "src/mypkg/tests/helpers.py",
                run_mutmut.MutmutScope(
                    source_paths=("src/",), do_not_mutate=("src/**/tests/*",)
                ),
                [],
                "do_not_mutate paths must not reach mutmut",
                id="do-not-mutate",
            ),
            pytest.param(
                "src/pkg/api/client.py src/pkg/models.py",
                run_mutmut.MutmutScope(
                    source_paths=("src/",), only_mutate=("src/pkg/api/*",)
                ),
                ["pkg.api.client.*"],
                "only_mutate must narrow source_paths",
                id="only-mutate",
            ),
            pytest.param(
                "src/mypkg/calc.py src/mypkg/test_calc.py",
                run_mutmut.MutmutScope(
                    source_paths=("src/",), do_not_mutate=("src/**/test_*.py",)
                ),
                ["mypkg.calc.*"],
                "only mutable source files should reach mutmut",
                id="test-only-exclusion",
            ),
        ],
    )
    def test_scope_patterns_filter_changed_files(
        self,
        files: str,
        scope: run_mutmut.MutmutScope,
        expected_globs: list[str],
        reason: str,
    ) -> None:
        """Configured source and exclusion patterns filter changed files."""
        globs = run_mutmut.files_to_module_globs(files, "src/", scope)
        assert globs == expected_globs, reason

    def test_glob_patterns_do_not_match_by_basename(self) -> None:
        """Glob patterns match paths, not matching basenames anywhere."""
        scope = run_mutmut.MutmutScope(source_paths=("src/",), only_mutate=("calc.py",))
        globs = run_mutmut.files_to_module_globs("src/pkg/calc.py", "src/", scope)
        assert globs == [], "only_mutate patterns must match the full relative path"

    def test_test_like_substrings_do_not_exclude_production_modules(self) -> None:
        """Only conventional test names are excluded, not incidental substrings."""
        scope = run_mutmut.MutmutScope(source_paths=("src/",))
        globs = run_mutmut.files_to_module_globs(
            "src/pkg/contest.py src/pkg/latest.py src/pkg/attestation.py",
            "src/",
            scope,
        )
        assert globs == ["pkg.contest.*", "pkg.latest.*", "pkg.attestation.*"], (
            "modules whose names merely contain 'test' must remain mutable"
        )

    def test_file_outside_prefix_keeps_full_module_path(self) -> None:
        """A file outside the strip prefix is translated without stripping."""
        assert run_mutmut.files_to_module_globs(
            "other/mod.py",
            "src/",
            run_mutmut.MutmutScope(source_paths=(".",)),
        ) == ["other.mod.*"], (
            "files outside the prefix should keep their full module path"
        )

    def test_prefix_strip_removes_only_trailing_separator(self) -> None:
        """Only the trailing separator is stripped; leading ones are kept."""
        assert run_mutmut.files_to_module_globs(
            "src/mod.py",
            "/src/",
            run_mutmut.MutmutScope(source_paths=("src/",)),
        ) == ["src.mod.*"], (
            "a leading slash in the prefix must not strip the file's own prefix"
        )


class TestMutmutScopeConfig:
    """Loading of mutmut's file-selection configuration."""

    def test_loads_path_filters_from_pyproject(self, tmp_path: Path) -> None:
        """The tool.mutmut table supplies source and exclusion patterns."""
        (tmp_path / "pyproject.toml").write_text(
            "[tool.mutmut]\n"
            'source_paths = ["src/"]\n'
            'only_mutate = ["src/api/*"]\n'
            'do_not_mutate = ["src/api/tests/*"]\n',
            encoding="utf-8",
        )
        scope = run_mutmut._load_mutmut_scope(tmp_path)
        assert scope == run_mutmut.MutmutScope(
            source_paths=("src/",),
            only_mutate=("src/api/*",),
            do_not_mutate=("src/api/tests/*",),
        )

    def test_loads_path_filters_from_setup_cfg(self, tmp_path: Path) -> None:
        """The mutmut section supports setup.cfg path-list values."""
        (tmp_path / "setup.cfg").write_text(
            "[mutmut]\nsource_paths =\n    src/\ndo_not_mutate =\n    src/tests/*\n",
            encoding="utf-8",
        )
        scope = run_mutmut._load_mutmut_scope(tmp_path)
        assert scope == run_mutmut.MutmutScope(
            source_paths=("src/",), do_not_mutate=("src/tests/*",)
        )

    @pytest.mark.parametrize("case", INVALID_MUTMUT_SCOPE_CASES)
    def test_rejects_invalid_scope_configuration(
        self,
        tmp_path: Path,
        case: InvalidMutmutScopeCase,
    ) -> None:
        """Invalid or missing mutmut scope settings fail with context."""
        if case.config_name is not None and case.contents is not None:
            (tmp_path / case.config_name).write_text(case.contents, encoding="utf-8")

        with pytest.raises(case.expected_type) as excinfo:
            run_mutmut._load_mutmut_scope(tmp_path)

        assert case.expected_message in str(excinfo.value), (
            "scope configuration errors should name the invalid setting"
        )
