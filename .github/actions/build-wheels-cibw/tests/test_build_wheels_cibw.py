"""Exercise the wheel build fragment from a separate package checkout."""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

import pytest
import yaml

from composite_fragments import (
    ActionContext,
    CompositeStep,
    FragmentEnvironment,
    ambient_env,
    require_posix_host,
    run_step,
)

if typ.TYPE_CHECKING:
    import subprocess

ACTION = Path(__file__).resolve().parents[1]
MANIFEST = yaml.safe_load((ACTION / "action.yml").read_text(encoding="utf-8"))
STEPS: list[CompositeStep] = MANIFEST["runs"]["steps"]


@pytest.fixture
def context() -> ActionContext:
    """Supply package inputs and the interpreter resolved by setup-python."""
    defaults = {
        key: value["default"]
        for key, value in MANIFEST["inputs"].items()
        if "default" in value
    }
    return ActionContext(
        inputs={
            **defaults,
            "python-version": "3.13",
            "cibw-arch": "x86_64",
            "artifact-name": "wheels-linux",
        },
        runner_os="Linux",
        runner_arch="X64",
        action_path=str(ACTION),
        step_outputs={"host": {"python-path": "/host python/python"}},
    )


def _build(
    tmp_path: Path, context: ActionContext, status: int = 0
) -> subprocess.CompletedProcess[str]:
    """Record the actual environment and argument boundaries seen by uvx."""
    require_posix_host()
    stub = tmp_path / "uvx"
    stub.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$CIBW_ARCHS" "$CIBW_SKIP" "$@"\nexit {status}\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    env = ambient_env()
    env["PATH"] = f"{tmp_path}:{env['PATH']}"
    fragment = next(step for step in STEPS if step.get("id") == "build")
    return run_step(
        fragment,
        context,
        FragmentEnvironment(env, tmp_path, tmp_path / "outputs"),
        "build",
    )


def test_default_build(tmp_path: Path, context: ActionContext) -> None:
    """The host Python runs the pinned tool with the declared defaults."""
    result = _build(tmp_path, context)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "x86_64",
        "pp*",
        "--python",
        "/host python/python",
        "--from",
        "cibuildwheel==4.4.0",
        "cibuildwheel",
        "--output-dir",
        "wheelhouse",
    ]


def test_matrix_override(tmp_path: Path, context: ActionContext) -> None:
    """Retain multi-pattern skips, version ranges and the tool exit code."""
    context.inputs.update(
        {
            "cibw-arch": "arm64",
            "cibw-skip": "pp* cp39-*",
            "output-dir": "dist-wheels",
            "cibw-version": ">=3.0,<4",
        }
    )
    result = _build(tmp_path, context, status=17)
    assert result.returncode == 17
    lines = result.stdout.splitlines()
    assert lines[:2] == ["arm64", "pp* cp39-*"]
    assert "cibuildwheel>=3.0,<4" in lines
    assert lines[-1] == "dist-wheels"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("output-dir", "../outside"),
        ("output-dir", "dist*"),
        ("artifact-name", ""),
        ("cibw-arch", " "),
        ("cibw-version", " @ https://example.invalid/tool"),
    ],
)
def test_invalid_input(
    tmp_path: Path, context: ActionContext, key: str, value: str
) -> None:
    """Reject invalid inputs before provisioning or running the build tool."""
    context.inputs[key] = value
    result = _build(tmp_path, context)
    assert result.returncode != 0
    assert key in result.stderr
    assert not result.stdout


def test_stale_wheels(tmp_path: Path, context: ActionContext) -> None:
    """An earlier build's directory must never become this run's upload."""
    (tmp_path / "wheelhouse").mkdir()
    result = _build(tmp_path, context)
    assert result.returncode != 0
    assert not result.stdout


def test_upload_contract(context: ActionContext) -> None:
    """Only wheel files from the selected directory reach the upload step."""
    context.inputs["output-dir"] = "custom"
    uses = [step["uses"] for step in STEPS if "uses" in step]
    assert all(re.search(r"@[a-f0-9]{40}$", ref) for ref in uses)
    upload = STEPS[-1]
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert context.render(upload["with"]["name"]) == "wheels-linux"
    assert context.render(upload["with"]["path"]) == "custom/*.whl"
    assert upload["with"]["if-no-files-found"] == "error"
    context.succeeded = False
    assert not context.evaluate_condition(upload)
