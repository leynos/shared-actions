"""Changed-file scope CLI tests for the mutmut runner."""

from __future__ import annotations

import dataclasses
import typing as typ

import pytest

from test_support.cyclopts_app_support import _invoke_cyclopts_successfully
from workflow_scripts import mutation_run_mutmut as run_mutmut
from workflow_scripts.tests.mutation_run_mutmut_cases import (
    INVALID_MUTMUT_SCOPE_CASES,
    InvalidMutmutScopeCase,
)
from workflow_scripts.tests.mutation_run_mutmut_support import (
    POSIX_SHIMS_ONLY,
    install_fake_uv,
    prepare_project,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def fake_uv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install a fake ``uv`` on PATH that serves run and results calls."""
    return install_fake_uv(tmp_path, monkeypatch)


@dataclasses.dataclass(frozen=True, slots=True)
class InvalidScopeTestContext:
    """Fixtures needed by invalid mutmut scope configuration cases."""

    project_dir: Path
    fake_uv: Path
    capsys: pytest.CaptureFixture[str]


class TestScopeEntry:
    """End-to-end changed-file scope behaviour of the CLI entry point."""

    @POSIX_SHIMS_ONLY
    def test_scoped_run_passes_module_globs(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_uv: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Changed files reach mutmut as module globs; summary is appended."""
        summary_file, results_file = prepare_project(tmp_path, monkeypatch)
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
        assert recorded.count("mutmut==3.10.0") >= 2, (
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
        assert "mutmut==3.10.0" in command_line, (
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
        prepare_project(tmp_path, monkeypatch)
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
        prepare_project(tmp_path, monkeypatch)
        (tmp_path / "pyproject.toml").unlink()

        _invoke_cyclopts_successfully(run_mutmut.app, [])

        run_lines = fake_uv.read_text(encoding="utf-8").splitlines()
        assert run_lines[0].split()[-2:] == ["mutmut", "run"], (
            "full runs should invoke mutmut without changed-module globs"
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
        summary_file, results_file = prepare_project(tmp_path, monkeypatch)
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
        _, results_file = prepare_project(tmp_path, monkeypatch)
        monkeypatch.setenv("INPUT_FILES", "README.md")
        _invoke_cyclopts_successfully(run_mutmut.app, [])
        assert not fake_uv.exists(), (
            "uv should never be invoked when the scope has no Python files"
        )
        assert results_file.read_text(encoding="utf-8") == "", (
            "the results file should stay empty on the short-circuit path"
        )

    @POSIX_SHIMS_ONLY
    def test_scoped_run_keeps_configured_test_like_module(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_uv: Path
    ) -> None:
        """A test-like module inside the configured scope reaches mutmut."""
        prepare_project(tmp_path, monkeypatch)
        (tmp_path / "pyproject.toml").write_text(
            '[tool.mutmut]\nsource_paths = ["src/"]\n', encoding="utf-8"
        )
        monkeypatch.setenv("INPUT_FILES", "src/pkg/tests/helper.py")
        _invoke_cyclopts_successfully(run_mutmut.app, [])
        run_arguments = fake_uv.read_text(encoding="utf-8").splitlines()[0].split()
        assert run_arguments[-2:] == ["run", "pkg.tests.helper.*"], (
            "the configured scope should retain a test-like module"
        )


@pytest.fixture
def invalid_scope_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_uv: Path,
    capsys: pytest.CaptureFixture[str],
) -> InvalidScopeTestContext:
    """Prepare the caller project and test fixtures for invalid config cases."""
    prepare_project(tmp_path, monkeypatch)
    (tmp_path / "pyproject.toml").unlink(missing_ok=True)
    (tmp_path / "setup.cfg").unlink(missing_ok=True)
    monkeypatch.setenv("INPUT_FILES", "tests/test_only.py")
    return InvalidScopeTestContext(tmp_path, fake_uv, capsys)
