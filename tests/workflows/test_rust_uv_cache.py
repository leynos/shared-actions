"""Ensure nested uv caches have meaningful inputs for a Rust consumer."""

from pathlib import Path

import pytest

from .workflow_expressions import requires_every
from .workflow_yaml import load_workflow

ACTIONS = Path(__file__).resolve().parents[2] / ".github/actions"


@pytest.mark.parametrize(
    "action", ["setup-rust", "generate-coverage", "macos-package", "rust-build-release"]
)
def test_uv_cache_needs_a_matching_consumer_file(action: str) -> None:
    """A missing file match disables the archive, including in release jobs."""
    manifest = load_workflow(ACTIONS / action / "action.yml")
    (inputs,) = [
        step["with"]
        for step in manifest["runs"]["steps"]
        if step.get("uses", "").startswith("astral-sh/setup-uv@")
    ]
    if action in {"macos-package", "rust-build-release"}:
        assert inputs["enable-cache"] is False
        return
    globs = inputs["cache-dependency-glob"].splitlines()
    arguments = ", ".join(f"'{glob}'" for glob in globs)
    assert requires_every(
        inputs["enable-cache"],
        [
            "inputs.cache-provider == 'github'",
            "runner.environment == 'github-hosted'",
            f"hashFiles({arguments}) != ''",
        ],
    )
