"""Integration coverage for the mutmut runner's real command boundary."""

from __future__ import annotations

import dataclasses
import os
import sys
import typing as typ

import pytest
from plumbum import local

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
    assert mutant_names, "a scoped real mutmut run should produce mutants"
    assert all(name.startswith("pkg.calc.") for name in mutant_names), (
        f"only the configured source module should be mutated: {mutant_names}"
    )
    assert os.environ["INPUT_FILES"] == "src/pkg/calc.py", (
        "the caller's environment should remain unchanged after the real run"
    )


def _sandbox_mutants(project: MutmutProject) -> list[str]:
    """Run mutmut once and return the names of the mutants it generated."""
    return sorted(_mutant_names(project.results_path))


def test_real_mutmut_baseline_sees_every_tracked_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seeding supplies a root file the tests read and costs no mutants.

    mutmut skips a sandbox copy newer than its source, so a seed that lost the
    modification time would report no mutants at all.
    """
    plain = _create_project(tmp_path / "plain", monkeypatch)
    _run_project(plain, monkeypatch)
    expected = _sandbox_mutants(plain)

    seeded = _create_project(tmp_path / "seeded", monkeypatch)
    (seeded.root / "schema.txt").write_text("value\n", encoding="utf-8")
    with (seeded.root / "tests/test_calc.py").open("a", encoding="utf-8") as tests:
        tests.write(
            "\nfrom pathlib import Path\n\n"
            "def test_reads_a_root_file() -> None:\n"
            "    assert Path('schema.txt').read_text() == 'value\\n'\n"
        )
    local["git"]["-C", str(seeded.root), "init", "--quiet"]()
    local["git"]["-C", str(seeded.root), "add", "schema.txt", "src", "tests"]()
    _run_project(seeded, monkeypatch)

    assert expected, "the unseeded project should produce mutants"
    assert _sandbox_mutants(seeded) == expected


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
    summary = project.summary_path.read_text(encoding="utf-8")
    assert "changed files contain no mutable source" in summary, (
        "an excluded-only change should record the no-source skip"
    )
    assert os.environ["INPUT_FILES"] == "src/pkg/tests/test_helper.py", (
        "the caller's environment should remain unchanged after the real run"
    )


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(("src/pkg/names.py", "NAME = 'x'\n"), id="declarations-only"),
        pytest.param(("src/pkg/check_test.py", "import os\n"), id="test-code-only"),
    ],
)
def test_a_walked_file_with_nothing_to_mutate_is_a_notice(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    change: tuple[str, str],
) -> None:
    """The filters work, so selecting no mutant is not a failure."""
    changed, content = change
    project = _create_project(tmp_path, monkeypatch)
    (project.root / changed).write_text(content, encoding="utf-8")
    monkeypatch.setenv("INPUT_FILES", changed)

    _run_project(project, monkeypatch)

    assert "::notice::the changed files hold nothing to mutate" in (
        capsys.readouterr().out
    )


def test_a_flat_layout_package_builds_beside_the_seeded_sandbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seeding must not put ``mutants/`` there before the project is built."""
    project = _create_project(tmp_path, monkeypatch)
    (project.root / "calc").mkdir()
    (project.root / "src/pkg/calc.py").rename(project.root / "calc/core.py")
    # A ``src`` directory would make this a src layout.
    (project.root / "src/pkg").rmdir()
    (project.root / "src").rmdir()
    (project.root / "tests/test_calc.py").write_text(
        _CALC_TEST.replace("pkg.calc", "calc.core"), encoding="utf-8"
    )
    (project.root / "pyproject.toml").write_text(
        "[build-system]\n"
        'requires = ["setuptools>=75"]\n'
        'build-backend = "setuptools.build_meta"\n\n'
        "[project]\n"
        'name = "calc"\n'
        'version = "0.1.0"\n'
        'requires-python = ">=3.13"\n'
        'dependencies = ["pytest>=8,<10"]\n\n'
        "[tool.mutmut]\n"
        'source_paths = ["calc/"]\n'
        'pytest_add_cli_args_test_selection = ["tests/"]\n',
        encoding="utf-8",
    )
    local["git"]["-C", str(project.root), "init", "--quiet"]()
    local["git"]["-C", str(project.root), "add", "calc", "tests", "pyproject.toml"]()
    monkeypatch.setenv("INPUT_MODULE_PREFIX_STRIP", "")

    _run_project(project, monkeypatch)

    assert _mutant_names(project.results_path), "the flat package should be mutated"


def test_globs_that_miss_a_file_with_mutants_fail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Filters that miss the change must not pass as nothing to mutate."""
    project = _create_project(tmp_path, monkeypatch)
    # Without the prefix the globs name ``src.pkg.calc``, which no mutant is.
    monkeypatch.setenv("INPUT_MODULE_PREFIX_STRIP", "")
    monkeypatch.setenv("INPUT_FILES", "src/pkg/calc.py")

    with pytest.raises(SystemExit) as failure:
        _run_project(project, monkeypatch)

    assert failure.value.code == 1
    output = capsys.readouterr().out
    assert "::notice::the changed files hold nothing to mutate" not in output
