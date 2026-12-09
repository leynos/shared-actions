"""Integration coverage for the mutmut runner's real command boundary."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

from test_support.cyclopts_app_support import _invoke_cyclopts_successfully
from workflow_scripts import mutation_run_mutmut as run_mutmut

if sys.platform == "win32":
    pytestmark = pytest.mark.skip(reason="mutmut requires a POSIX runtime")


def test_real_mutmut_scopes_source_and_skips_excluded_only_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real mutmut sees sanitized baseline env and the configured module glob."""
    project = tmp_path
    (project / "src/pkg").mkdir(parents=True)
    (project / "src/pkg/calc.py").write_text(
        "def positive(value: int) -> bool:\n    return value > 0\n",
        encoding="utf-8",
    )
    (project / "tests").mkdir()
    (project / "tests/test_calc.py").write_text(
        "import os\n"
        "from pkg.calc import positive\n\n"
        "def test_positive_values() -> None:\n"
        "    assert positive(1) is True\n"
        "    assert positive(-1) is False\n\n"
        "def test_workflow_inputs_are_absent_from_baseline() -> None:\n"
        "    assert 'INPUT_FILES' not in os.environ\n"
        "    assert 'INPUT_MODULE_PREFIX_STRIP' not in os.environ\n",
        encoding="utf-8",
    )
    (project / "pyproject.toml").write_text(
        "[project]\n"
        'name = "mutmut-runner-integration"\n'
        'version = "0.1.0"\n'
        'requires-python = ">=3.13"\n'
        'dependencies = ["pytest>=8,<9.2"]\n\n'
        "[tool.uv]\n"
        "package = false\n\n"
        "[tool.mutmut]\n"
        'source_paths = ["src/"]\n'
        'only_mutate = ["src/pkg/*"]\n'
        'do_not_mutate = ["src/pkg/tests/*"]\n'
        'pytest_add_cli_args_test_selection = ["tests/"]\n',
        encoding="utf-8",
    )
    summary_path = project / "summary.md"
    results_path = project / "results.txt"
    summary_path.touch()
    monkeypatch.chdir(project)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))
    monkeypatch.setenv("INPUT_FILES", "src/pkg/calc.py")
    monkeypatch.setenv("INPUT_MODULE_PREFIX_STRIP", "src/")
    monkeypatch.setenv("INPUT_RESULTS_FILE", str(results_path))

    repository = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory(prefix=".mutmut-e2e-", dir=repository) as work:
        monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(Path(work) / ".venv"))
        _invoke_cyclopts_successfully(run_mutmut.app, [])

        mutant_names = [
            line.split(":", maxsplit=1)[0].strip()
            for line in results_path.read_text(encoding="utf-8").splitlines()
            if "__mutmut_" in line
        ]
        assert mutant_names, "a scoped real mutmut run should produce mutants"
        assert all(name.startswith("pkg.calc.") for name in mutant_names), (
            f"only the configured source module should be mutated: {mutant_names}"
        )

        monkeypatch.setenv("INPUT_FILES", "src/pkg/tests/test_helper.py")
        _invoke_cyclopts_successfully(run_mutmut.app, [])

    assert results_path.read_text(encoding="utf-8") == "", (
        "an excluded-only change should replace results with an empty file"
    )
    summary = summary_path.read_text(encoding="utf-8")
    assert "changed files contain no mutable source" in summary, (
        "an excluded-only change should record the no-source skip"
    )
    assert os.environ["INPUT_FILES"] == "src/pkg/tests/test_helper.py", (
        "the caller's environment should remain unchanged after the real run"
    )
