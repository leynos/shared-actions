"""CLI runner tests for the mutmut run-and-summarize helper script.

The environment-isolation tests reproduce shared-actions#369: mutmut runs the
caller's test suite in-process as its baseline and must not inherit ``INPUT_*``.
"""

from __future__ import annotations

import json
import os
import typing as typ

import pytest
from plumbum import local

from test_support.cyclopts_app_support import _invoke_cyclopts_successfully
from workflow_scripts import mutation_run_mutmut as run_mutmut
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


class TestMainEntry:
    """End-to-end behaviour of the CLI entry point."""

    @POSIX_SHIMS_ONLY
    @pytest.mark.usefixtures("fake_uv")
    def test_failing_baseline_propagates_exit_code(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A non-zero mutmut run fails the step and logs to stderr."""
        prepare_project(tmp_path, monkeypatch)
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
        prepare_project(tmp_path, monkeypatch)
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

    def test_missing_summary_env_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A missing GITHUB_STEP_SUMMARY is a hard error."""
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
        with pytest.raises(SystemExit) as excinfo:
            run_mutmut.app([])
        assert excinfo.value.code == 1, (
            "a missing GITHUB_STEP_SUMMARY should exit with code 1"
        )


@pytest.mark.parametrize(
    "walked",
    [
        pytest.param({}, id="filters-match-nothing"),
        pytest.param({"src/pkg/other.py": {"a": 0}}, id="changed-file-not-walked"),
    ],
)
def test_an_empty_selection_that_points_at_the_filters_is_not_expected(
    tmp_path: Path, walked: dict[str, dict[str, int]]
) -> None:
    """No mutant anywhere, or a changed file never walked, stays a failure."""
    for name, keys in walked.items():
        meta = tmp_path / f"{name}.meta"
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(json.dumps({"exit_code_by_key": keys}), encoding="utf-8")

    assert not run_mutmut._holds_nothing_to_mutate(tmp_path, ["src/pkg/mod.py"])


def test_metadata_left_by_an_earlier_run_is_not_evidence(tmp_path: Path) -> None:
    """A stale sandbox cannot make a wrong filter look expected."""
    meta = tmp_path / "src/pkg/mod.py.meta"
    meta.parent.mkdir(parents=True)
    # An earlier run saw no mutant in the changed file; only this run's
    # metadata, which covers another file, may speak.
    meta.write_text(json.dumps({"exit_code_by_key": {}}), encoding="utf-8")
    os.utime(meta, (1_000_000_000, 1_000_000_000))
    other = tmp_path / "src/pkg/other.py.meta"
    other.write_text(json.dumps({"exit_code_by_key": {"a": 0}}), encoding="utf-8")

    assert not run_mutmut._holds_nothing_to_mutate(
        tmp_path, ["src/pkg/mod.py"], 2_000_000_000.0
    )


@pytest.mark.parametrize(
    ("document", "built"),
    [
        pytest.param('[project]\nname = "a"\n', False, id="virtual"),
        pytest.param("[build-system]\nrequires = []\n", True, id="build-system"),
        pytest.param("[tool.uv]\npackage = true\n", True, id="uv-package"),
        pytest.param("not toml [", False, id="unreadable"),
    ],
)
def test_only_built_projects_are_synced_first(
    tmp_path: Path, document: str, *, built: bool
) -> None:
    """The flat-layout failure only arises where uv builds the project."""
    (tmp_path / "pyproject.toml").write_text(document, encoding="utf-8")

    assert run_mutmut._is_built(tmp_path) is built


def test_the_sandbox_follows_the_configured_directory(tmp_path: Path) -> None:
    """A configured ``mutants_dir`` is where the metadata is looked for."""
    (tmp_path / "pyproject.toml").write_text(
        '[tool.mutmut]\nmutants_dir = "sandbox"\n', encoding="utf-8"
    )

    assert run_mutmut._mutants_dir(tmp_path) == "sandbox"


@pytest.mark.parametrize(
    ("elsewhere", "expected"),
    [
        pytest.param({}, False, id="no-mutant-anywhere"),
        pytest.param({"a": 0}, True, id="mutants-elsewhere"),
    ],
)
def test_an_empty_changed_file_is_expected_only_beside_mutants(
    tmp_path: Path, elsewhere: dict[str, int], *, expected: bool
) -> None:
    """A tree with no mutant at all points at the filters."""
    (tmp_path / "src").mkdir()
    for name, keys in (("changed", {}), ("other", elsewhere)):
        (tmp_path / f"src/{name}.py.meta").write_text(
            json.dumps({"exit_code_by_key": keys}), encoding="utf-8"
        )

    result = run_mutmut._holds_nothing_to_mutate(tmp_path, ["src/changed.py"])

    assert result is expected
