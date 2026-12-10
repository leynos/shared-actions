"""Contract for the cargo-mutants install command.

``cargo binstall`` falls back to a source build when no prebuilt binary
matches the runner. Without ``--locked`` that fallback resolves the
dependency tree to the newest permitted versions and can pull in a
transitive crate whose MSRV exceeds the pinned nightly toolchain, failing
the install before any mutant runs (issue #364).
"""

from __future__ import annotations

import shlex

import pytest
from _mutation_workflow_test_support import (
    WORKFLOW_NAMES,
    WORKFLOWS_DIR,
    jobs,
    steps,
)

pytestmark = pytest.mark.skipif(
    not all((WORKFLOWS_DIR / name).exists() for name in WORKFLOW_NAMES),
    reason="workflow files not present in this working copy (e.g. inside "
    "mutmut's mutants/ sandbox, which does not copy .github/)",
)


def test_cargo_mutants_install_is_locked() -> None:
    """The cargo-mutants install pins its dependency resolution with --locked.

    ``cargo binstall`` falls back to a source build when no prebuilt binary
    matches the runner. Without ``--locked`` that fallback resolves the
    dependency tree to the newest permitted versions and can pull in a
    transitive crate whose MSRV exceeds the pinned nightly toolchain, failing
    the install before any mutant runs (issue #364).
    """
    install_steps = [
        step
        for job in jobs("mutation-cargo.yml").values()
        for step in steps(job)
        if step.get("name") == "Install cargo-mutants"
    ]
    assert install_steps, "mutation-cargo.yml must install cargo-mutants"
    for step in install_steps:
        run = step.get("run")
        assert isinstance(run, str), "install step must have a run block"
        binstall_lines = [line for line in run.splitlines() if "cargo binstall" in line]
        assert binstall_lines, "install step must invoke cargo binstall"
        for line in binstall_lines:
            arguments = shlex.split(line, comments=True)
            assert "--locked" in arguments, (
                f"cargo binstall must pass --locked as an argument so the "
                f"source-build fallback honours the committed Cargo.lock "
                f"(issue #364): {line.strip()!r}"
            )
