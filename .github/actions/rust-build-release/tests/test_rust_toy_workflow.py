"""Tests for the rust-toy-app end-to-end workflow manifest."""

from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOW_PATH = Path(__file__).resolve().parents[3] / "workflows" / "rust-toy-app.yml"


def _load_workflow() -> dict[str, object]:
    """Load the rust-toy-app workflow manifest."""
    return yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))


def _verify_artefacts_script() -> str:
    """Return the shell script from the Verify artefacts workflow step."""
    workflow = _load_workflow()
    jobs = workflow["jobs"]
    build_release = jobs["build-release"]
    steps = build_release["steps"]
    verify_step = next(step for step in steps if step.get("id") == "verify-artefacts")
    return verify_step["run"]


def test_rust_build_release_call_keeps_default_manpage_discovery() -> None:
    """The clap_mangen toy workflow must not opt out of man-page discovery."""
    workflow = _load_workflow()
    jobs = workflow["jobs"]
    build_release = jobs["build-release"]
    steps = build_release["steps"]
    build_steps = [
        step
        for step in steps
        if step.get("uses") == "./.github/actions/rust-build-release"
    ]

    assert build_steps
    for step in build_steps:
        with_inputs = step.get("with", {})
        assert "skip-man-page-discovery" not in with_inputs


def test_verify_artefacts_uses_stable_manpage_path() -> None:
    """The workflow should verify the generated-man path emitted by build.rs."""
    script = _verify_artefacts_script()

    assert (
        'manpage_path="target/generated-man/${{ matrix.target }}/release/'
        'rust-toy-app.1"'
    ) in script
    assert 'test -f "$manpage_path"' in script
    assert 'echo "manpage=rust-toy-app/$manpage_path" >> "$GITHUB_OUTPUT"' in script
    assert 'echo "manpage-relative=${manpage_path}" >> "$GITHUB_OUTPUT"' in script
    assert "release/build/rust-toy-app-*/out/rust-toy-app.1" not in script


def test_freebsd_build_uses_sysroot_before_shared_verification() -> None:
    """Cross-compile the FreeBSD fixture without a container or target execution."""
    steps = _load_workflow()["jobs"]["build-release"]["steps"]
    freebsd = "matrix.target == 'x86_64-unknown-freebsd'"
    setup, build = [step for step in steps if step.get("if") == freebsd]
    assert setup["uses"].startswith("taiki-e/setup-cross-toolchain-action@")
    assert setup["with"]["target"] == "${{ matrix.target }}"
    assert build["working-directory"] == "rust-toy-app"
    assert (
        build["run"] == 'cargo build --locked --release --target "${{ matrix.target }}"'
    )
    verify = next(step for step in steps if step.get("id") == "verify-artefacts")
    assert "if" not in verify
    assert steps.index(build) < steps.index(verify)
    regular = next(
        step
        for step in steps
        if step.get("uses") == "./.github/actions/rust-build-release"
    )
    assert regular["if"] == "matrix.target != 'x86_64-unknown-freebsd'"
