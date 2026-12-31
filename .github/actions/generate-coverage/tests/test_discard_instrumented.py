"""Run the optional cleanup step against a recording Cargo executable."""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
import yaml

from composite_fragments import (
    ActionContext,
    FragmentEnvironment,
    ambient_env,
    bash_path,
    require_posix_host,
    run_lifecycle,
)

ACTION = Path(__file__).resolve().parents[1] / "action.yml"


@pytest.mark.parametrize(
    ("overrides", "report", "runs"),
    [
        ({}, "coverage.info", True),
        ({"build-only": "true"}, "coverage.info", False),
        ({"coverage-command": "custom"}, "coverage.info", False),
        ({"discard-instrumented-tree": "false"}, "coverage.info", False),
        ({}, "", False),
        ({}, "target/llvm-cov-target/coverage.info", False),
        ({}, "custom/coverage.info", False),
    ],
)
def test_cleanup_after_builtin_report(
    tmp_path: Path, overrides: dict[str, str], report: str, *, runs: bool
) -> None:
    """Only opt-in report generation cleans the selected Cargo workspace."""
    require_posix_host()
    manifest: dict[str, typ.Any] = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
    step = next(
        s
        for s in manifest["runs"]["steps"]
        if s.get("name") == "Discard instrumented Rust build"
    )
    assert manifest["inputs"]["discard-instrumented-tree"]["default"] == "false"
    context = ActionContext(
        inputs={"discard-instrumented-tree": "true", **overrides},
        runner_os="Linux",
        runner_arch="X64",
        action_path=str(ACTION.parent),
        step_outputs={
            "rust": {"file": report},
            "detect": {"cargo_manifest": "nested crate/Cargo.toml"},
        },
    )
    cargo = tmp_path / "cargo"
    cargo.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > args\n", encoding="utf-8")
    cargo.chmod(0o755)
    if report:
        (tmp_path / report).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / report).write_text("report", encoding="utf-8")
    env = ambient_env()
    for key in (
        "CARGO_LLVM_COV_TARGET_DIR",
        "CARGO_LLVM_COV_BUILD_DIR",
        "CARGO_BUILD_BUILD_DIR",
    ):
        env.pop(key, None)
    if report.startswith("custom/"):
        env["CARGO_LLVM_COV_TARGET_DIR"] = "custom"
    env["PATH"] = f"{bash_path(tmp_path)}:/usr/bin:/bin"
    result = run_lifecycle(
        [step],
        context,
        FragmentEnvironment(base_env=env, cwd=tmp_path, output_dir=tmp_path / "out"),
    )
    if "/" in report:
        assert result.returncode != 0
        assert (tmp_path / report).is_file()
    else:
        assert result.returncode == 0, result.stderr
    args = tmp_path / "args"
    assert args.exists() == runs
    if runs:
        assert args.read_text().splitlines() == [
            "llvm-cov",
            "clean",
            "--manifest-path",
            "nested crate/Cargo.toml",
            "--offline",
        ]
