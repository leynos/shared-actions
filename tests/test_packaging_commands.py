"""Verify the package facade's explicit native child-process boundary."""

from __future__ import annotations

import json
import os
import sys
import typing as typ

import pytest
from plumbum.commands.processes import ProcessExecutionError

from test_support.packaging_commands import run_package_child
from test_support.packaging_records import PackagingProject

if typ.TYPE_CHECKING:
    from pathlib import Path


def _package_project(project_dir: Path, package_source: str) -> PackagingProject:
    """Create a project record whose package entrypoint uses the test source."""
    package_script = project_dir / "package.py"
    package_script.write_text(package_source, encoding="utf-8")
    return PackagingProject(
        project_dir=project_dir,
        build_script=project_dir / "build.py",
        package_script=package_script,
        polythene_command=("polythene",),
    )


def _python_uv_transport(project_dir: Path) -> str:
    """Write a tiny uv-compatible dispatcher and return Python as its binary."""
    (project_dir / "run").write_text(
        "import runpy, sys\nrunpy.run_path(sys.argv[1], run_name='__main__')\n",
        encoding="utf-8",
    )
    return sys.executable


def _captured_environment() -> dict[str, str]:
    """Return only explicit wrapper values required by the child test."""
    environment = {
        "RUSTC_WRAPPER": "/captured/toolchain/rustc-wrapper",
        "RUSTDOC": "/captured/toolchain/rustdoc",
        "PACKAGING_CONTROL": "captured-only",
        "LC_ALL": "C",
    }
    if os.name == "nt":
        system_root = os.environ.get("SYSTEMROOT")
        if system_root is not None:
            environment["SYSTEMROOT"] = system_root
    return environment


def test_package_child_receives_only_captured_environment(
    tmp_path: Path,
) -> None:
    """Use exactly the supplied environment and project working directory.

    Parameters
    ----------
    tmp_path : Path
        Temporary project directory used as the child's working directory.
    """
    result_path = tmp_path / "child-state.json"
    project = _package_project(
        tmp_path,
        "import json, os\n"
        "from pathlib import Path\n"
        f"Path({str(result_path)!r}).write_text(\n"
        "    json.dumps({'environment': dict(os.environ), 'cwd': os.getcwd()}),\n"
        "    encoding='utf-8',\n"
        ")\n"
        "print('package completed')\n",
    )
    uv_transport = _python_uv_transport(tmp_path)
    environment = _captured_environment()
    parent_environment = dict(os.environ)

    output = run_package_child(
        project,
        environment,
        lambda name: uv_transport if name == "uv" else None,
    )

    assert output == "package completed\n", (
        "Successful package output must be returned unchanged"
    )
    observed = json.loads(result_path.read_text(encoding="utf-8"))
    if sys.platform == "darwin":
        # CoreFoundation may populate this key after the child starts.
        observed["environment"].pop("__CF_USER_TEXT_ENCODING", None)
    assert observed["environment"] == environment, (
        "The package child must receive only the explicitly captured environment"
    )
    assert observed["cwd"] == str(tmp_path), (
        "The package script must run from its cloned project directory"
    )
    assert "PATH" not in observed["environment"], (
        "Ambient PATH must not leak into the package child"
    )
    assert "HOME" not in observed["environment"], (
        "A parent-only environment key must not leak into the package child"
    )
    assert dict(os.environ) == parent_environment, (
        "Package execution must not mutate the parent process environment"
    )


def test_package_child_reports_missing_uv_from_injected_lookup(
    tmp_path: Path,
) -> None:
    """Reject absent uv before attempting to start a child process.

    Parameters
    ----------
    tmp_path : Path
        Temporary project directory for the package entrypoint.
    """
    project = _package_project(tmp_path, "print('unreachable')\n")

    with pytest.raises(FileNotFoundError, match="uv executable"):
        run_package_child(project, {}, lambda _: None)


def test_package_child_preserves_nonzero_status_and_output(
    tmp_path: Path,
) -> None:
    """Keep the child command, exit status, stdout and stderr on failure.

    Parameters
    ----------
    tmp_path : Path
        Temporary project directory used by the package child.
    """
    project = _package_project(
        tmp_path,
        "import sys\n"
        "print('partial package output')\n"
        "print('package diagnostic', file=sys.stderr)\n"
        "raise SystemExit(23)\n",
    )
    uv_transport = _python_uv_transport(tmp_path)

    with pytest.raises(ProcessExecutionError) as raised:
        run_package_child(
            project,
            _captured_environment(),
            lambda name: uv_transport if name == "uv" else None,
        )

    error = raised.value
    assert error.argv == (uv_transport, "run", project.package_script.as_posix()), (
        "Failure diagnostics must retain the exact child argument vector"
    )
    assert error.retcode == 23, "Failure diagnostics must retain the child status"
    assert error.stdout == "partial package output\n", (
        "Failure diagnostics must retain captured standard output"
    )
    assert error.stderr == "package diagnostic\n", (
        "Failure diagnostics must retain captured standard error"
    )
