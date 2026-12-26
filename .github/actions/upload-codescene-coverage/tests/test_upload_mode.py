"""Behavioural contracts for the CodeScene coverage upload step.

The step's own ``run:`` body is executed in bash with a stand-in
``cs-coverage`` on ``PATH``, bound through the same environment variables the
composite action sets, so each test exercises the shipped script rather than
a copy of it. Extracted from #408.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ACTION_YML = Path(__file__).resolve().parents[1] / "action.yml"
#: A Cobertura report with one record, so the step sends it to the CLI.
REPORT = '<coverage><class filename="a.py"/></coverage>\n'
#: What ``cs-coverage`` 1.0.101 prints, with status 0, for an unknown repository.
REJECTION = (
    "Usage error: It seems you upload for repo: 'r' and branch: 'main' "
    "but we could not find any project analysing this repo and branch "
    "with the provided access token!"
)
#: The step under test, by its name in ``action.yml``.
UPLOAD_STEP = "Upload coverage to CodeScene"


def _upload_script() -> str:
    """Return the upload step's ``run:`` body from the action manifest."""
    manifest = yaml.safe_load(ACTION_YML.read_text(encoding="utf-8"))
    step = next(
        step for step in manifest["runs"]["steps"] if step.get("name") == UPLOAD_STEP
    )
    return str(step["run"])


def _write_stub_cli(directory: Path, *, message: str = "", status: int = 0) -> None:
    """Write a ``cs-coverage`` stand-in that prints each argument on its own line.

    Printing ``"$@"`` one per line keeps argument boundaries visible, so a
    report path split on whitespace shows up as extra lines. The stand-in then
    prints *message*, if any, to standard error and exits with *status*.
    """
    cli = directory / "cs-coverage"
    cli.write_text(
        "#!/usr/bin/env bash\n"
        "printf 'argument: %s\\n' \"$@\"\n"
        + (f"printf '%s\\n' {shlex.quote(message)} >&2\n" if message else "")
        + f"exit {status}\n",
        encoding="utf-8",
    )
    cli.chmod(0o755)


def _run_upload(
    tmp_path: Path,
    *,
    search_path: str,
    coverage_file: str = "coverage.xml",
    report_format: str = "cobertura",
) -> subprocess.CompletedProcess[str]:
    """Run the upload step in *tmp_path* with *search_path* as ``PATH``.

    GitHub runs a ``bash`` step with ``-e -o pipefail``, so the flags are
    mirrored here.
    """
    if sys.platform == "win32":
        pytest.skip("bash integration tests are not supported on Windows")
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not found on PATH")
    return subprocess.run(  # noqa: S603,TID251 - exercise the action's bash.
        [bash, "-e", "-o", "pipefail", "-c", _upload_script()],
        check=False,
        capture_output=True,
        cwd=tmp_path,
        env=os.environ
        | {
            "PATH": search_path,
            "COVERAGE_FILE": coverage_file,
            "INPUT_FORMAT": report_format,
            "GITHUB_REPOSITORY": "example/project",
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
            "CS_ACCESS_TOKEN": "token",
        },
        text=True,
    )


def _stub_path(tmp_path: Path) -> str:
    """Return a ``PATH`` that finds the stand-in CLI before anything else."""
    return f"{tmp_path}{os.pathsep}{os.environ['PATH']}"


@pytest.mark.parametrize(
    "report",
    [
        pytest.param("coverage.xml", id="plain"),
        pytest.param("reports/line coverage.xml", id="spaced"),
    ],
)
def test_upload_sends_the_report_as_line_coverage(tmp_path: Path, report: str) -> None:
    """A present report is uploaded in its format as the line-coverage metric.

    The spaced path must reach the CLI as one argument, which only a quoted
    expansion in the step preserves.
    """
    path = tmp_path / report
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(REPORT, encoding="utf-8")
    _write_stub_cli(tmp_path)

    result = _run_upload(
        tmp_path, search_path=_stub_path(tmp_path), coverage_file=report
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        f"argument: {value}"
        for value in (
            "upload",
            "--format",
            "cobertura",
            "--metric",
            "line-coverage",
            report,
        )
    ]


def test_upload_refuses_a_missing_report_and_names_it(tmp_path: Path) -> None:
    """A missing report stops the upload before the CLI is called."""
    _write_stub_cli(tmp_path)

    result = _run_upload(
        tmp_path, search_path=_stub_path(tmp_path), coverage_file="absent.xml"
    )

    assert result.returncode == 1
    assert "Coverage file not found: absent.xml" in result.stderr
    assert "argument:" not in result.stdout


def test_upload_refuses_when_the_cli_is_not_installed(tmp_path: Path) -> None:
    """Without ``cs-coverage`` on ``PATH`` the step fails and says why.

    ``PATH`` holds only an empty directory plus the directory of ``bash``
    itself, so no ``cs-coverage`` elsewhere on the host can be found.
    """
    (tmp_path / "coverage.xml").write_text(REPORT, encoding="utf-8")
    empty = tmp_path / "bin"
    empty.mkdir()
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not found on PATH")
    search_path = f"{empty}{os.pathsep}{Path(bash).parent}"
    if shutil.which("cs-coverage", path=search_path) is not None:
        pytest.skip("cs-coverage is installed beside bash on this host")

    result = _run_upload(tmp_path, search_path=search_path)

    assert result.returncode == 1
    assert "cs-coverage CLI not found" in result.stderr


@pytest.mark.parametrize("status", [0, 1])
def test_upload_warns_when_codescene_has_no_project(
    tmp_path: Path, status: int
) -> None:
    """A rejection for want of a project warns, whatever status the CLI returns."""
    (tmp_path / "coverage.xml").write_text(REPORT, encoding="utf-8")
    _write_stub_cli(tmp_path, message=REJECTION, status=status)

    result = _run_upload(tmp_path, search_path=_stub_path(tmp_path))

    assert result.returncode == 0, result.stderr
    assert REJECTION in result.stdout, (
        f"the CLI's own message is missing from: {result.stdout}"
    )
    assert "::warning title=CodeScene upload rejected::" in result.stdout, (
        f"no rejection warning in: {result.stdout}"
    )
    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert summary.startswith("CodeScene upload rejected:"), (
        f"the step summary does not record the rejection: {summary}"
    )
    assert "example/project" in summary, (
        f"the step summary does not name the repository: {summary}"
    )


@pytest.mark.parametrize(
    ("report_format", "content"),
    [
        pytest.param("lcov", "", id="lcov"),
        pytest.param("cobertura", "<coverage><packages/></coverage>\n", id="cobertura"),
        pytest.param(
            "cobertura",
            '<coverage><package name="p"><classes/></package></coverage>\n',
            id="cobertura-empty-classes-element",
        ),
    ],
)
def test_upload_skips_a_report_without_records(
    tmp_path: Path, report_format: str, content: str
) -> None:
    """A repository with no code to measure skips the upload and says so."""
    (tmp_path / "report").write_text(content, encoding="utf-8")
    _write_stub_cli(tmp_path, status=1)

    result = _run_upload(
        tmp_path,
        search_path=_stub_path(tmp_path),
        coverage_file="report",
        report_format=report_format,
    )

    assert result.returncode == 0, result.stderr
    assert "::notice title=CodeScene upload skipped::" in result.stdout, (
        f"no skip notice in: {result.stdout}"
    )
    assert "argument:" not in result.stdout, (
        f"the CLI was called for an empty report: {result.stdout}"
    )
    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "no records" in summary, (
        f"the step summary does not give the reason: {summary}"
    )


@pytest.mark.parametrize(
    ("report_format", "content"),
    [
        pytest.param("lcov", "TN:\nSF:elsewhere/a.rs\nend_of_record\n", id="lcov"),
        pytest.param("cobertura", REPORT, id="cobertura"),
        pytest.param(
            "cobertura",
            '<coverage>\n<class\n  name="a"/>\n</coverage>\n',
            id="cobertura-tag-split-across-lines",
        ),
    ],
)
def test_upload_keeps_any_other_failure(
    tmp_path: Path, report_format: str, content: str
) -> None:
    """Another CLI failure, such as unmatched paths, keeps its status and message."""
    message = "The coverage data does not contains any records related to the repo"
    (tmp_path / "report").write_text(content, encoding="utf-8")
    _write_stub_cli(tmp_path, message=message, status=3)

    result = _run_upload(
        tmp_path,
        search_path=_stub_path(tmp_path),
        coverage_file="report",
        report_format=report_format,
    )

    assert result.returncode == 3, (
        f"the CLI's status was not kept; output: {result.stdout}{result.stderr}"
    )
    assert message in result.stdout, (
        f"the CLI's own message is missing from: {result.stdout}"
    )


def test_upload_fails_when_the_report_cannot_be_read(tmp_path: Path) -> None:
    """A read failure is reported as one, not mistaken for an empty report.

    A stand-in ``grep`` returns its error status, which holds for any user,
    where an unreadable file would still be readable by root.
    """
    (tmp_path / "coverage.xml").write_text(REPORT, encoding="utf-8")
    _write_stub_cli(tmp_path)
    grep = tmp_path / "grep"
    grep.write_text("#!/usr/bin/env bash\nexit 2\n", encoding="utf-8")
    grep.chmod(0o755)

    result = _run_upload(tmp_path, search_path=_stub_path(tmp_path))

    assert result.returncode == 2, (
        f"the read failure was not kept; output: {result.stdout}{result.stderr}"
    )
    assert "could not be read: coverage.xml" in result.stderr, (
        f"the report is not named in: {result.stderr}"
    )
    assert "CodeScene upload skipped" not in result.stdout, (
        f"a read failure was reported as a skip: {result.stdout}"
    )
