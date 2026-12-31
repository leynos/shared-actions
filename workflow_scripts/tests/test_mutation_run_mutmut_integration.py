"""Integration coverage for the mutmut runner's real command boundary."""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import typing as typ

import pytest

from test_support.cyclopts_app_support import _invoke_cyclopts_successfully
from workflow_scripts import mutation_run_mutmut as run_mutmut

if typ.TYPE_CHECKING:
    from pathlib import Path

if sys.platform == "win32":
    pytestmark = pytest.mark.skip(reason="mutmut requires a POSIX runtime")

_CALC_SOURCE = "def positive(value: int) -> bool:\n    return value > 0\n"

_CALC_TEST = (
    "import os\n"
    "from pkg.calc import positive\n\n"
    "def test_positive_values() -> None:\n"
    "    assert positive(1) is True\n"
    "    assert positive(-1) is False\n\n"
    "def test_workflow_inputs_are_absent_from_baseline() -> None:\n"
    "    assert 'INPUT_FILES' not in os.environ\n"
    "    assert 'INPUT_MODULE_PREFIX_STRIP' not in os.environ\n"
)

_PYPROJECT = (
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
    'pytest_add_cli_args_test_selection = ["tests/"]\n'
)


@dataclasses.dataclass(frozen=True, slots=True)
class MutmutProject:
    """Paths and context for one real mutmut run."""

    root: Path
    summary_path: Path
    results_path: Path
    environment: Path


def _create_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MutmutProject:
    """Create a small caller project configured for a scoped mutmut run."""
    for name in ("INPUT_FILES", "INPUT_MUTMUT_VERSION", "INPUT_EXTRA_ARGS"):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "project"
    (root / "src/pkg").mkdir(parents=True)
    (root / "src/pkg/calc.py").write_text(_CALC_SOURCE, encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests/test_calc.py").write_text(_CALC_TEST, encoding="utf-8")
    (root / "pyproject.toml").write_text(_PYPROJECT, encoding="utf-8")
    summary_path = root / "summary.md"
    results_path = root / "results.txt"
    summary_path.touch()
    monkeypatch.chdir(root)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))
    monkeypatch.setenv("INPUT_MODULE_PREFIX_STRIP", "src/")
    monkeypatch.setenv("INPUT_RESULTS_FILE", str(results_path))
    monkeypatch.setenv("INPUT_EVIDENCE_FILE", str(root / "execution.json"))
    # Beside the project, not in this repository: other tests copy the whole
    # repository while this one runs.
    environment = tmp_path / "environment"
    return MutmutProject(root, summary_path, results_path, environment)


def _run_project(project: MutmutProject, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the CLI inside a temporary uv project environment."""
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(project.environment))
    _invoke_cyclopts_successfully(run_mutmut.app, [])


def _mutant_names(results_path: Path) -> list[str]:
    """Return the mutant names listed in a results file."""
    return [
        line.split(":", maxsplit=1)[0].strip()
        for line in results_path.read_text(encoding="utf-8").splitlines()
        if "__mutmut_" in line
    ]


def test_real_mutmut_scopes_source_change_to_configured_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scoped source change runs the intended module with a clean baseline."""
    project = _create_project(tmp_path, monkeypatch)
    monkeypatch.setenv("INPUT_FILES", "src/pkg/calc.py")

    _run_project(project, monkeypatch)

    mutant_names = _mutant_names(project.results_path)
    evidence = json.loads((project.root / "execution.json").read_text(encoding="utf-8"))
    assert sorted(mutant_names) == evidence["expected_ids"]
    assert evidence["status"] == "complete"
    assert mutant_names, "a scoped real mutmut run should produce mutants"
    assert all(name.startswith("pkg.calc.") for name in mutant_names), (
        f"only the configured source module should be mutated: {mutant_names}"
    )
    assert os.environ["INPUT_FILES"] == "src/pkg/calc.py", (
        "the caller's environment should remain unchanged after the real run"
    )


def test_real_mutmut_skips_excluded_only_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An excluded-only change skips mutmut and records the no-source note."""
    project = _create_project(tmp_path, monkeypatch)
    monkeypatch.setenv("INPUT_FILES", "src/pkg/tests/test_helper.py")

    _run_project(project, monkeypatch)

    assert project.results_path.read_text(encoding="utf-8") == "", (
        "an excluded-only change should replace results with an empty file"
    )
    evidence = json.loads((project.root / "execution.json").read_text(encoding="utf-8"))
    assert evidence["status"] == "skipped"
    summary = project.summary_path.read_text(encoding="utf-8")
    assert "changed files contain no mutable source" in summary, (
        "an excluded-only change should record the no-source skip"
    )
    assert os.environ["INPUT_FILES"] == "src/pkg/tests/test_helper.py", (
        "the caller's environment should remain unchanged after the real run"
    )
