"""Unit tests for the mutmut run-and-summarize helper script.

The module-glob prefix, noise-rejection, status-accumulation, exact
survivor/summary Markdown, and ``uv run --with`` argv tests below kill
the ``mutation_run_mutmut`` survivors tracked in #341.
"""

from __future__ import annotations

import configparser
import dataclasses
import os
import stat
import sys
import tomllib
import typing as typ

import pytest
from plumbum import local

from test_support.cyclopts_app_support import _invoke_cyclopts_successfully
from workflow_scripts import mutation_run_mutmut as run_mutmut

if typ.TYPE_CHECKING:
    from pathlib import Path

# The reusable workflows only run on ubuntu-latest; the fake tool shims
# are POSIX shell scripts, so Windows falls through to the real tools
# (where a real mutmut failure can coincidentally satisfy assertions).
POSIX_SHIMS_ONLY = pytest.mark.skipif(
    sys.platform == "win32", reason="fake uv helper emits POSIX sh"
)

RESULTS_TEXT = """\
warning: The config paths_to_mutate is deprecated.
    mypkg.calc.x_add__mutmut_1: killed
    mypkg.calc.x_clamp__mutmut_1: survived
    mypkg.calc.x_clamp__mutmut_2: no tests
    mypkg.io.x_read__mutmut_3: timeout
"""


@dataclasses.dataclass(frozen=True, slots=True)
class InvalidMutmutScopeCase:
    """Inputs and expected error for one invalid scope configuration."""

    config_name: str | None
    contents: str | None
    expected_type: type[Exception]
    expected_message: str


INVALID_MUTMUT_SCOPE_CASES = [
    pytest.param(
        InvalidMutmutScopeCase(
            None,
            None,
            ValueError,
            "mutmut configuration must define source_paths",
        ),
        id="missing-configuration",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            "[tool.mutmut]\n",
            ValueError,
            "mutmut source_paths must contain at least one path",
        ),
        id="missing-source-paths",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            "[tool.mutmut]\nsource_paths = []\n",
            ValueError,
            "mutmut source_paths must contain at least one path",
        ),
        id="empty-source-paths",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut\nsource_paths = ["src/"]\n',
            tomllib.TOMLDecodeError,
            "Expected ']'",
        ),
        id="malformed-pyproject-toml",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            "tool = 1\n",
            TypeError,
            "pyproject.toml [tool] must be a table",
        ),
        id="non-table-tool-setting",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            "[tool]\nmutmut = 1\n",
            TypeError,
            "pyproject.toml [tool.mutmut] must be a table",
        ),
        id="non-table-mutmut-setting",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            "[tool.mutmut]\nsource_paths = 1\n",
            TypeError,
            "mutmut source_paths must be a string or an array of strings",
        ),
        id="scalar-source-paths",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut]\nsource_paths = ["src/", 1]\n',
            TypeError,
            "mutmut source_paths must contain only strings",
        ),
        id="non-string-source-path",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut]\nsource_paths = ["src/"]\nonly_mutate = true\n',
            TypeError,
            "mutmut only_mutate must be a string or an array of strings",
        ),
        id="scalar-only-mutate",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut]\nsource_paths = ["src/"]\nonly_mutate = ["src/api/*", 1]\n',
            TypeError,
            "mutmut only_mutate must contain only strings",
        ),
        id="non-string-only-mutate-entry",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut]\nsource_paths = ["src/"]\ndo_not_mutate = false\n',
            TypeError,
            "mutmut do_not_mutate must be a string or an array of strings",
        ),
        id="scalar-do-not-mutate",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut]\nsource_paths = ["src/"]\n'
            'do_not_mutate = ["src/tests/*", 1]\n',
            TypeError,
            "mutmut do_not_mutate must contain only strings",
        ),
        id="non-string-do-not-mutate-entry",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "setup.cfg",
            "[mutmut]\n",
            ValueError,
            "mutmut source_paths must contain at least one path",
        ),
        id="setup-cfg-missing-source-paths",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "setup.cfg",
            "[mutmut]\nsource_paths =\n",
            ValueError,
            "mutmut source_paths must contain at least one path",
        ),
        id="setup-cfg-empty-source-paths",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "setup.cfg",
            "[mutmut\nsource_paths = src/\n",
            configparser.Error,
            "setup.cfg",
        ),
        id="malformed-setup-cfg",
    ),
]


@dataclasses.dataclass(frozen=True, slots=True)
class InvalidScopeTestContext:
    """Fixtures needed by invalid mutmut scope configuration cases."""

    project_dir: Path
    fake_uv: Path
    capsys: pytest.CaptureFixture[str]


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


class TestParseResults:
    """Parsing of ``mutmut results --all true`` output."""

    def test_result_lines_parse_and_noise_is_ignored(self) -> None:
        """Result lines parse; warnings and blanks are skipped."""
        results = run_mutmut.parse_results(RESULTS_TEXT)
        assert [result.status for result in results] == [
            "killed",
            "survived",
            "no tests",
            "timeout",
        ], "each result line should parse to its status with noise skipped"
        assert results[1].name == "mypkg.calc.x_clamp__mutmut_1", (
            "parsed results should retain the mutant name"
        )

    def test_names_with_spaces_are_treated_as_noise(self) -> None:
        """A ``name: status`` line whose name has a space is not a result."""
        assert run_mutmut.parse_results("foo bar__mutmut_2: survived") == [], (
            "a spaced name should be rejected as noise, not parsed as a mutant"
        )

    def test_counts_group_by_status(self) -> None:
        """Status counts aggregate across mutants."""
        results = run_mutmut.parse_results(RESULTS_TEXT)
        assert run_mutmut.count_statuses(results) == {
            "killed": 1,
            "survived": 1,
            "no tests": 1,
            "timeout": 1,
        }, "status counts should aggregate across mutants"

    def test_counts_accumulate_repeated_status(self) -> None:
        """A status seen twice is counted twice, not reset to one."""
        results = [
            run_mutmut.MutantResult(name="a__mutmut_1", status="killed"),
            run_mutmut.MutantResult(name="b__mutmut_1", status="killed"),
        ]
        assert run_mutmut.count_statuses(results) == {"killed": 2}, (
            "repeated statuses should accumulate rather than reset"
        )


class TestRenderSummary:
    """Markdown rendering of mutmut results."""

    def test_survivor_table_lists_survived_and_untested(self) -> None:
        """Survived and no-tests mutants appear in the table."""
        rendered = run_mutmut.render_summary(run_mutmut.parse_results(RESULTS_TEXT))
        assert "## Mutation testing results (mutmut)" in rendered, (
            "the summary should carry the mutmut results heading"
        )
        assert "- **killed:** 1" in rendered, "the summary should list the killed count"
        assert "| `mypkg.calc.x_clamp__mutmut_1` | survived |" in rendered, (
            "survived mutants should appear in the survivor table"
        )
        assert "| `mypkg.calc.x_clamp__mutmut_2` | no tests |" in rendered, (
            "no-tests mutants should appear in the survivor table"
        )
        assert "x_read__mutmut_3" not in rendered.split("Surviving mutants")[1], (
            "timed-out mutants should not appear in the survivor table"
        )

    def test_exact_markdown_layout(self) -> None:
        """The rendered Markdown matches the contracted layout byte-for-byte."""
        results = [
            run_mutmut.MutantResult(name="pkg.mod.x_f__mutmut_1", status="killed"),
            run_mutmut.MutantResult(name="pkg.mod.x_f__mutmut_2", status="killed"),
            run_mutmut.MutantResult(name="pkg.mod.x_g__mutmut_1", status="survived"),
            run_mutmut.MutantResult(name="pkg.mod.x_h__mutmut_1", status="no tests"),
        ]
        expected = (
            "## Mutation testing results (mutmut)\n"
            "\n"
            "- **killed:** 2\n"
            "- **no tests:** 1\n"
            "- **survived:** 1\n"
            "\n"
            "### Surviving mutants\n"
            "\n"
            "Inspect a survivor with `uv run mutmut show <name>`.\n"
            "\n"
            "| Mutant | Status |\n"
            "| ------ | ------ |\n"
            "| `pkg.mod.x_g__mutmut_1` | survived |\n"
            "| `pkg.mod.x_h__mutmut_1` | no tests |\n"
        )
        assert run_mutmut.render_summary(results) == expected, (
            "the summary Markdown should match the contracted layout exactly"
        )

    def test_empty_results_render_message(self) -> None:
        """No mutants yields the exact explanatory message."""
        assert (
            run_mutmut.render_summary([])
            == "## Mutation testing results (mutmut)\n\nNo mutants were tested.\n"
        ), "empty results should render the exact explanatory message"


class TestMutmutCommand:
    """Construction of the ``uv run --with`` argument prefix.

    Kills the ``uv run --with`` argv-contract survivors tracked in #341.
    """

    def test_pins_version_and_subcommands(self) -> None:
        """The prefix injects the pinned mutmut and the run subcommand."""
        assert run_mutmut._mutmut_command("3.6.0") == [
            "run",
            "--with",
            "mutmut==3.6.0",
            "mutmut",
        ], "the uv prefix should pin the requested mutmut version verbatim"


@pytest.fixture
def fake_uv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install a fake ``uv`` on PATH that scripts run/results calls.

    ``mutmut run`` invocations exit with ``FAKE_MUTMUT_RUN_EXIT`` and dump
    their environment to ``uv-env.txt``; ``mutmut results`` invocations
    print canned results. All arguments are appended to ``uv-args.txt``.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    args_file = tmp_path / "uv-args.txt"
    env_file = tmp_path / "uv-env.txt"
    results_text = RESULTS_TEXT.replace("\n", "\\n")
    script = bin_dir / "uv"
    script.write_text(
        "#!/bin/sh\n"
        f'printf \'%s \' "$@" >> "{args_file}"\n'
        f"printf '\\n' >> \"{args_file}\"\n"
        'case "$*" in\n'
        f"  *results*) printf '{results_text}' ;;\n"
        f'  *run*mutmut*) env > "{env_file}"; exit "${{FAKE_MUTMUT_RUN_EXIT:-0}}" ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:{local.env['PATH']}")
    monkeypatch.setitem(local.env, "PATH", f"{bin_dir}:{local.env['PATH']}")
    return args_file


class TestMainEntry:
    """End-to-end behaviour of the CLI entry point."""

    def _prepare(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> tuple[Path, Path]:
        """Prepare a clean temporary caller project and summary outputs."""
        # Ignore workflow inputs inherited from the surrounding CI process.
        for name in ("INPUT_FILES", "INPUT_MUTMUT_VERSION", "INPUT_EXTRA_ARGS"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv("INPUT_MODULE_PREFIX_STRIP", raising=False)
        (tmp_path / "pyproject.toml").write_text(
            "[tool.mutmut]\n"
            'source_paths = ["src/"]\n'
            'do_not_mutate = ["src/**/test_*.py", "src/**/tests/*"]\n',
            encoding="utf-8",
        )
        monkeypatch.chdir(tmp_path)
        summary_file = tmp_path / "summary.md"
        summary_file.touch()
        results_file = tmp_path / "results.txt"
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
        monkeypatch.setenv("INPUT_RESULTS_FILE", str(results_file))
        return summary_file, results_file

    @POSIX_SHIMS_ONLY
    def test_scoped_run_passes_module_globs(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_uv: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Changed files reach mutmut as module globs; summary is appended."""
        summary_file, results_file = self._prepare(tmp_path, monkeypatch)
        previous_summary = "Earlier workflow summary.\n\n"
        summary_file.write_text(previous_summary, encoding="utf-8")
        monkeypatch.setenv("INPUT_FILES", "src/mypkg/calc.py")
        _invoke_cyclopts_successfully(run_mutmut.app, [])
        recorded = fake_uv.read_text(encoding="utf-8")
        assert "mutmut run mypkg.calc.*" in recorded.replace("  ", " "), (
            "changed files should reach mutmut run as module globs"
        )
        # Both the run and results sub-invocations must pin the version, so a
        # dropped version anywhere leaves a bare ``mutmut==None`` behind.
        assert "mutmut==None" not in recorded, (
            "every mutmut sub-invocation should pin the requested version"
        )
        assert recorded.count("mutmut==3.6.0") >= 2, (
            "both the run and results invocations should pin the version"
        )
        for token in ("results", "--all", "true"):
            assert token in recorded.split(), (
                f"the results invocation should pass the {token!r} argument"
            )
        assert "survived" in results_file.read_text(encoding="utf-8"), (
            "the results file should capture the mutmut results output"
        )
        summary = summary_file.read_text(encoding="utf-8")
        assert summary.startswith(previous_summary), (
            "publishing results should preserve existing summary content"
        )
        assert summary[len(previous_summary) :].startswith(
            "## Mutation testing results"
        ), "the mutation summary should be appended after existing content"
        assert "Surviving mutants" in summary, (
            "the job summary should include the survivors section"
        )
        # Structured diagnostics carry the contracted keys and values.
        out = capsys.readouterr().out
        command_line = next(
            line for line in out.splitlines() if "mutation_mutmut_command=" in line
        )
        assert command_line.startswith('mutation_mutmut_command=["uv"'), (
            "the command diagnostic should name uv under its exact key"
        )
        assert "mutmut==3.6.0" in command_line, (
            "the command diagnostic should record the pinned version"
        )
        assert "mutation_mutmut_exit_code=0" in out, (
            "a clean run should report exit code 0 under its exact key"
        )
        counts_line = next(
            line for line in out.splitlines() if "mutation_mutmut_counts=" in line
        )
        assert "survived" in counts_line, (
            "the counts diagnostic should carry the parsed status tallies"
        )

    @POSIX_SHIMS_ONLY
    def test_scoped_run_applies_configured_include_and_exclude_filters(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_uv: Path
    ) -> None:
        """The CLI passes only globs allowed by the caller's config."""
        self._prepare(tmp_path, monkeypatch)
        (tmp_path / "pyproject.toml").write_text(
            "[tool.mutmut]\n"
            'source_paths = ["src/"]\n'
            'only_mutate = ["src/pkg/api/*"]\n'
            'do_not_mutate = ["src/pkg/api/tests/*"]\n',
            encoding="utf-8",
        )
        monkeypatch.setenv(
            "INPUT_FILES",
            "src/pkg/api/client.py src/pkg/api/tests/helper.py src/pkg/models/data.py",
        )

        _invoke_cyclopts_successfully(run_mutmut.app, [])

        run_arguments = fake_uv.read_text(encoding="utf-8").splitlines()[0].split()
        assert run_arguments[-2:] == ["run", "pkg.api.client.*"], (
            "only the included and non-excluded source module should reach mutmut"
        )

    @POSIX_SHIMS_ONLY
    def test_full_run_does_not_load_changed_file_scope(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_uv: Path
    ) -> None:
        """An empty file list runs mutmut without requiring helper scope config."""
        self._prepare(tmp_path, monkeypatch)
        (tmp_path / "pyproject.toml").unlink()

        _invoke_cyclopts_successfully(run_mutmut.app, [])

        run_lines = fake_uv.read_text(encoding="utf-8").splitlines()
        assert run_lines[0].split()[-2:] == ["mutmut", "run"], (
            "full runs should invoke mutmut without changed-module globs"
        )

    @POSIX_SHIMS_ONLY
    @pytest.mark.usefixtures("fake_uv")
    def test_failing_baseline_propagates_exit_code(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A non-zero mutmut run fails the step and logs to stderr."""
        self._prepare(tmp_path, monkeypatch)
        monkeypatch.setenv("FAKE_MUTMUT_RUN_EXIT", "3")
        monkeypatch.setitem(local.env, "FAKE_MUTMUT_RUN_EXIT", "3")
        with pytest.raises(SystemExit) as excinfo:
            run_mutmut.app([])
        assert excinfo.value.code == 3, (
            "a failing mutmut run should propagate its exit code"
        )
        captured = capsys.readouterr()
        assert "mutation_mutmut_error=mutmut run failed with exit code 3" in (
            captured.err
        ), "the failure diagnostic and message should be written to stderr"
        assert "mutation_mutmut_error=" not in captured.out, (
            "the failure diagnostic must not leak onto stdout"
        )

    @pytest.mark.parametrize("exit_code", [0, 3], ids=["success", "nonzero-exit"])
    @POSIX_SHIMS_ONLY
    def test_mutation_run_isolates_and_restores_environment(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_uv: Path,
        exit_code: int,
    ) -> None:
        """Mutmut sees no workflow inputs and the caller environment is restored.

        Reproduces shared-actions#369: the caller sets
        ``INPUT_MODULE_PREFIX_STRIP=""``; without sanitization that value
        reaches mutmut's in-process pytest baseline and breaks tests that
        read the ambient environment. A separate sentinel proves unrelated
        variables remain available to the baseline.
        """
        self._prepare(tmp_path, monkeypatch)
        input_values = {
            "INPUT_FILES": "src/mypkg/calc.py",
            "INPUT_MODULE_PREFIX_STRIP": "",
        }
        for name, value in input_values.items():
            monkeypatch.setenv(name, value)
            monkeypatch.setitem(local.env, name, value)
        monkeypatch.setenv("MUTMUT_TEST_SENTINEL", "keep-me")
        monkeypatch.setitem(local.env, "MUTMUT_TEST_SENTINEL", "keep-me")
        if exit_code:
            monkeypatch.setenv("FAKE_MUTMUT_RUN_EXIT", str(exit_code))
            monkeypatch.setitem(local.env, "FAKE_MUTMUT_RUN_EXIT", str(exit_code))

        if exit_code:
            with pytest.raises(SystemExit) as excinfo:
                run_mutmut.app([])
            assert excinfo.value.code == exit_code, (
                "mutmut's failure code should still propagate"
            )
        else:
            _invoke_cyclopts_successfully(run_mutmut.app, [])

        env_dump = (tmp_path / "uv-env.txt").read_text(encoding="utf-8")
        leaked = [line for line in env_dump.splitlines() if line.startswith("INPUT_")]
        assert not leaked, (
            f"no INPUT_* variable should reach the mutmut subprocess, found {leaked}"
        )
        assert "MUTMUT_TEST_SENTINEL=keep-me" in env_dump.splitlines(), (
            "non-INPUT_ environment variables should reach the mutmut subprocess"
        )
        for name, value in input_values.items():
            assert os.environ[name] == value, (
                f"{name} should be restored in the process environment"
            )
            assert local.env[name] == value, (
                f"{name} should be restored for later calls"
            )

    @pytest.mark.parametrize("exit_code", [0, 7], ids=["success", "failure"])
    def test_mutation_runner_receives_filtered_environment_copy(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        exit_code: int,
    ) -> None:
        """The injectable runner receives a filtered child-only environment."""
        monkeypatch.setenv("INPUT_MODULE_PREFIX_STRIP", "")
        monkeypatch.setenv("MUTMUT_TEST_SENTINEL", "keep-me")
        received_command: list[str] | None = None
        received_env: dict[str, str] | None = None

        def runner(command: list[str], env: dict[str, str]) -> int:
            """Capture the process inputs and return the chosen exit code."""
            nonlocal received_command, received_env
            received_command = command
            received_env = env
            return exit_code

        if exit_code:
            with pytest.raises(SystemExit) as excinfo:
                run_mutmut._run_mutation_testing([], "3.6.0", "", runner=runner)
            assert excinfo.value.code == exit_code, (
                "the injected process runner's failure code should propagate"
            )
        else:
            run_mutmut._run_mutation_testing([], "3.6.0", "", runner=runner)

        assert received_command is not None, "the runner should receive a command"
        assert received_env is not None, "the runner should receive an env mapping"
        assert received_env is not os.environ, (
            "the runner should receive a child-only environment copy"
        )
        assert "INPUT_MODULE_PREFIX_STRIP" not in received_env, (
            "workflow input values must be removed from the child environment"
        )
        assert received_env.get("MUTMUT_TEST_SENTINEL") == "keep-me", (
            "unrelated variables must remain available to the baseline"
        )
        assert os.environ["INPUT_MODULE_PREFIX_STRIP"] == "", (
            "filtering the child environment must not alter the process environment"
        )
        assert received_command == [
            "uv",
            "run",
            "--with",
            "mutmut==3.6.0",
            "mutmut",
            "run",
        ], "the injected runner should receive the complete mutmut run command"
        expected_outcome = "failed" if exit_code else "completed"
        captured = capsys.readouterr()
        assert f"mutation_mutmut_outcome={expected_outcome}" in captured.out, (
            "the run outcome should use a bounded status value"
        )
        assert "mutation_mutmut_run_duration_seconds=" in captured.out, (
            "the process boundary should report its elapsed duration"
        )

    @pytest.mark.parametrize("case", INVALID_MUTMUT_SCOPE_CASES)
    def test_invalid_scope_fails_before_test_only_short_circuit(
        self,
        invalid_scope_context: InvalidScopeTestContext,
        case: InvalidMutmutScopeCase,
    ) -> None:
        """Invalid scope config fails clearly before a changed-file no-op."""
        project_dir = invalid_scope_context.project_dir
        (project_dir / "pyproject.toml").unlink(missing_ok=True)
        (project_dir / "setup.cfg").unlink(missing_ok=True)
        if case.config_name is not None and case.contents is not None:
            (project_dir / case.config_name).write_text(case.contents, encoding="utf-8")
        with pytest.raises(SystemExit) as excinfo:
            run_mutmut.app([])

        assert excinfo.value.code == 1, (
            "invalid source configuration must fail the step"
        )
        captured = invalid_scope_context.capsys.readouterr()
        assert "Could not load mutmut source configuration" in captured.err, (
            "invalid scope configuration should produce a clear error"
        )
        assert case.expected_message in captured.err, (
            "the error should identify the invalid configuration: "
            f"{case.expected_message}"
        )
        assert "mutation_mutmut_outcome=configuration_error" in captured.out, (
            "invalid scope configuration should emit a bounded outcome"
        )
        assert not invalid_scope_context.fake_uv.exists(), (
            "invalid configuration must fail before invoking uv"
        )

    def test_test_only_scope_short_circuits_with_summary(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_uv: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A test-only change window skips mutmut and notes the no-op.

        Reproduces agent-helper-scripts#74: a lone changed test file maps
        to no mutants, so the run short-circuits as a graceful no-op
        instead of aborting mutmut with an empty filter.
        """
        summary_file, results_file = self._prepare(tmp_path, monkeypatch)
        monkeypatch.setenv(
            "INPUT_FILES", "src/mypkg/tests/test_post_turn_quality_stop_hook.py"
        )
        _invoke_cyclopts_successfully(run_mutmut.app, [])
        assert not fake_uv.exists(), (
            "uv should never be invoked when the scope has no mutable source"
        )
        assert results_file.read_text(encoding="utf-8") == "", (
            "the results file should stay empty on the short-circuit path"
        )
        assert "no mutable source" in summary_file.read_text(encoding="utf-8"), (
            "the job summary should record the graceful no-op"
        )
        captured = capsys.readouterr()
        assert "mutation_mutmut_outcome=skipped_no_mutable_source" in captured.out, (
            "a no-source run should emit a bounded skip outcome"
        )

    def test_scope_without_python_files_short_circuits(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_uv: Path
    ) -> None:
        """A scope containing no Python files skips mutmut entirely."""
        _, results_file = self._prepare(tmp_path, monkeypatch)
        monkeypatch.setenv("INPUT_FILES", "README.md")
        _invoke_cyclopts_successfully(run_mutmut.app, [])
        assert not fake_uv.exists(), (
            "uv should never be invoked when the scope has no Python files"
        )
        assert results_file.read_text(encoding="utf-8") == "", (
            "the results file should stay empty on the short-circuit path"
        )

    def test_missing_summary_env_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A missing GITHUB_STEP_SUMMARY is a hard error."""
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
        with pytest.raises(SystemExit) as excinfo:
            run_mutmut.app([])
        assert excinfo.value.code == 1, (
            "a missing GITHUB_STEP_SUMMARY should exit with code 1"
        )


@pytest.fixture
def invalid_scope_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_uv: Path,
    capsys: pytest.CaptureFixture[str],
) -> InvalidScopeTestContext:
    """Prepare the caller project and test fixtures for invalid config cases."""
    TestMainEntry()._prepare(tmp_path, monkeypatch)
    (tmp_path / "pyproject.toml").unlink(missing_ok=True)
    (tmp_path / "setup.cfg").unlink(missing_ok=True)
    monkeypatch.setenv("INPUT_FILES", "tests/test_only.py")
    return InvalidScopeTestContext(tmp_path, fake_uv, capsys)
