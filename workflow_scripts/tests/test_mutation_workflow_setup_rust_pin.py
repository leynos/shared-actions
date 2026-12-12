"""Contracts for the Setup Rust pin used by the mutation workflows.

Setup Rust is referenced remotely by full SHA so its cache-save post hook
survives workflow-source relocation. These tests pin the exact revision,
prove it declares every input the workflows forward, and keep the previous
revision's missing inputs recorded as a fixture.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import typing as typ
from pathlib import Path

import pytest
import yaml
from _mutation_workflow_test_support import (
    RELOCATE_STEP,
    REPO_ROOT,
    WORKFLOW_NAMES,
    WORKFLOWS_DIR,
    jobs,
    step_names,
    steps,
)

POST_HOOK_SMOKE_WORKFLOW = "test-mutation-cargo-post-hook.yml"
REMOTE_SETUP_RUST_PREFIX = "leynos/shared-actions/.github/actions/setup-rust@"
SETUP_RUST_MANIFEST = ".github/actions/setup-rust/action.yml"

#: Revision of this repository that Setup Rust must reference. Keep it in sync
#: with the ``uses`` value in both mutation workflows; all three change
#: together. It is the last commit on the default branch that changed the
#: action, so its ``action.yml`` is the input contract the workflows must meet.
EXPECTED_SETUP_RUST_SHA = "0724d40faefa28df83bb1228408b744d910ffe0a"

#: Input surface of the 2026-07-05 revision the workflows previously reused
#: from ``resolve-workflow-source``. Squash merges keep that revision off the
#: default branch, so its metadata is checked in and read without history or
#: network access.
PREVIOUS_SETUP_RUST_ACTION = (
    Path(__file__).resolve().parent / "fixtures" / "setup-rust-action-62733fd.yml"
)

#: Inputs the workflows forward that the previous revision did not declare.
PREVIOUS_PIN_MISSING_INPUTS = frozenset(
    {"install-mold", "install-clang-lld", "cache-provider", "save-cache"}
)

pytestmark = pytest.mark.skipif(
    not all((WORKFLOWS_DIR / name).exists() for name in WORKFLOW_NAMES),
    reason="workflow files not present in this working copy (e.g. inside "
    "mutmut's mutants/ sandbox, which does not copy .github/)",
)


def test_mutants_setup_rust_survives_workflow_source_relocation() -> None:
    """Setup Rust is remote, pinned by full SHA, and skipped under act."""
    workflow_steps = steps(jobs("mutation-cargo.yml")["mutants"])
    names = step_names(workflow_steps)
    assert "Setup Rust" in names, "mutants job must contain a Setup Rust step"
    assert RELOCATE_STEP in names, "mutants job must relocate workflow-src"
    setup_rust = workflow_steps[names.index("Setup Rust")]
    uses = setup_rust.get("uses")

    assert isinstance(uses, str)
    assert re.fullmatch(
        rf"{re.escape(REMOTE_SETUP_RUST_PREFIX)}[0-9a-f]{{40}}", uses
    ), "mutants:Setup Rust must use the remote action pinned by a full SHA"
    assert setup_rust.get("if") == "${{ env.ACT != 'true' }}"

    relocate = workflow_steps[names.index(RELOCATE_STEP)]
    run = relocate.get("run")
    assert isinstance(run, str)
    assert '"${RUNNER_TEMP}/workflow-src"' in run


def test_hosted_post_hook_smoke_uses_the_same_setup_rust_pin() -> None:
    """The hosted teardown smoke test exercises the production action pin."""
    mutants_steps = steps(jobs("mutation-cargo.yml")["mutants"])
    mutants_setup = next(
        step for step in mutants_steps if step.get("name") == "Setup Rust"
    )
    smoke_steps = steps(jobs(POST_HOOK_SMOKE_WORKFLOW)["post-hook"])
    smoke_setup = next(step for step in smoke_steps if step.get("name") == "Setup Rust")
    smoke_names = step_names(smoke_steps)

    uses = mutants_setup.get("uses")
    assert isinstance(uses, str)
    assert re.fullmatch(rf"{re.escape(REMOTE_SETUP_RUST_PREFIX)}[0-9a-f]{{40}}", uses)
    assert smoke_setup.get("uses") == uses
    assert RELOCATE_STEP in smoke_names
    assert smoke_names.index("Setup Rust") < smoke_names.index(RELOCATE_STEP)

    relocate = smoke_steps[smoke_names.index(RELOCATE_STEP)]
    run = relocate.get("run")
    assert isinstance(run, str)
    assert '"${GITHUB_WORKSPACE}/workflow-src"' in run
    assert '"${RUNNER_TEMP}/workflow-src"' in run


def test_hosted_post_hook_smoke_enables_cache_save_post_steps() -> None:
    """The smoke workflow must register Setup Rust's cache-save post hook."""
    workflow_steps = steps(jobs(POST_HOOK_SMOKE_WORKFLOW)["post-hook"])
    setup_rust = next(
        step for step in workflow_steps if step.get("name") == "Setup Rust"
    )
    inputs = setup_rust.get("with")

    assert isinstance(inputs, dict)
    assert inputs.get("cache-provider") == "github"
    assert inputs.get("save-cache") == "true"


def _setup_rust_steps() -> list[dict[str, object]]:
    """Return every Setup Rust step in the mutation and smoke workflows."""
    setup_rust_steps = [
        *steps(jobs("mutation-cargo.yml")["mutants"]),
        *steps(jobs(POST_HOOK_SMOKE_WORKFLOW)["post-hook"]),
    ]
    selected = [step for step in setup_rust_steps if step.get("name") == "Setup Rust"]
    assert len(selected) == 2, "both workflows must run Setup Rust"
    return selected


def _forwarded_setup_rust_inputs() -> set[str]:
    """Return every input name the Setup Rust steps forward."""
    forwarded: set[str] = set()
    for step in _setup_rust_steps():
        forwarded.update(typ.cast("dict[str, object]", step.get("with") or {}))
    return forwarded


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    """Run git in the repository root and return the completed process.

    CI must not skip the pin contract, so a missing git fails there. A local
    developer without git may skip.
    """
    git = shutil.which("git")
    if git is None:
        if os.environ.get("CI"):
            msg = "git is required to verify the setup-rust pin contract in CI"
            raise AssertionError(msg)
        pytest.skip("git not found on PATH")
    return subprocess.run(  # noqa: S603,TID251 - read a pinned blob.
        [git, *args],
        capture_output=True,
        check=False,
        cwd=REPO_ROOT,
        text=True,
    )


def _is_shallow_checkout() -> bool:
    """Return whether the working checkout lacks full history."""
    completed = _git("rev-parse", "--is-shallow-repository")
    return completed.returncode == 0 and completed.stdout.strip() == "true"


def _git_show(path: str, revision: str) -> str:
    """Return the blob at ``revision:path``.

    The pin contract is enforced in CI. A shallow checkout cannot resolve an
    arbitrary revision, so fetch that revision explicitly and retry. If it is
    still unavailable, a CI run fails; only a local run skips, because a
    developer may legitimately be offline.
    """
    completed = _git("show", f"{revision}:{path}")
    if completed.returncode != 0:
        _git("fetch", "--no-tags", "--depth=1", "origin", revision)
        completed = _git("show", f"{revision}:{path}")
    if completed.returncode != 0:
        if os.environ.get("CI"):
            msg = (
                f"revision {revision} could not be read in CI: "
                f"{completed.stderr.strip()}"
            )
            raise AssertionError(msg)
        if _is_shallow_checkout():
            pytest.skip(f"revision {revision} is unavailable in a shallow checkout")
        msg = f"revision {revision} could not be read: {completed.stderr.strip()}"
        raise AssertionError(msg)
    return completed.stdout


def _declared_inputs(document: dict[str, object]) -> set[str]:
    """Return the input names an action manifest declares."""
    inputs = document.get("inputs")
    assert isinstance(inputs, dict), "setup-rust action must declare inputs"
    return set(inputs)


def _missing_forwarded_inputs(declared: set[str]) -> set[str]:
    """Return the forwarded inputs the declared action inputs lack."""
    return _forwarded_setup_rust_inputs() - declared


def test_setup_rust_pins_match_expected_revision() -> None:
    """Both workflows pin the revision these contracts were written against."""
    pins = set()
    for step in _setup_rust_steps():
        uses = step.get("uses")
        assert isinstance(uses, str)
        match = re.fullmatch(
            rf"{re.escape(REMOTE_SETUP_RUST_PREFIX)}([0-9a-f]{{40}})", uses
        )
        assert match is not None, f"Setup Rust must pin by SHA, got {uses!r}"
        pins.add(match.group(1))
    assert pins == {EXPECTED_SETUP_RUST_SHA}, (
        "both workflows must pin the expected setup-rust revision; a pin that "
        f"drifts from {EXPECTED_SETUP_RUST_SHA} needs this contract updated "
        f"too, got {sorted(pins)}"
    )


def test_pinned_revision_declares_every_forwarded_input() -> None:
    """The action at the exact pinned SHA declares every forwarded input.

    Inspecting the current checkout is not enough: a workflow can keep a stale
    pin that predates an input the step forwards. GitHub ignores an undeclared
    input at runtime, so a caller asking for it would silently get nothing.
    CI fetches the pinned revision when the checkout lacks it, so this contract
    runs there rather than skipping.
    """
    document = typ.cast(
        "dict[str, object]",
        yaml.safe_load(_git_show(SETUP_RUST_MANIFEST, EXPECTED_SETUP_RUST_SHA)),
    )
    missing = sorted(_missing_forwarded_inputs(_declared_inputs(document)))
    assert not missing, (
        f"setup-rust at {EXPECTED_SETUP_RUST_SHA} does not declare {missing}; "
        f"the action ignores those inputs at runtime, so advance the pin to a "
        f"revision that declares them"
    )


def test_the_previous_pin_lacks_the_forwarded_inputs() -> None:
    """The 2026-07-05 pin fails the same contract, recording why it advanced.

    Squash merges keep that revision off the default branch, so its input
    surface is checked in as a fixture. The same ``_missing_forwarded_inputs``
    check the current pin uses runs here, so removing or inverting the contract
    fails both tests.
    """
    document = typ.cast(
        "dict[str, object]",
        yaml.safe_load(PREVIOUS_SETUP_RUST_ACTION.read_text(encoding="utf-8")),
    )
    missing = _missing_forwarded_inputs(_declared_inputs(document))
    assert missing == PREVIOUS_PIN_MISSING_INPUTS, (
        "the previous pin's missing inputs changed; re-derive the fixture and "
        f"both workflow inputs, got {sorted(missing)}"
    )


def test_a_missing_git_fails_the_contract_in_ci(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CI may not skip the pin contract when git is unavailable."""
    monkeypatch.setenv("CI", "1")
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(AssertionError, match="git is required"):
        _git("rev-parse", "HEAD")


def test_a_missing_git_skips_the_contract_locally(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A local developer without git records a skip, not a failure."""
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(pytest.skip.Exception):
        _git("rev-parse", "HEAD")


def _failed_git(*args: str) -> subprocess.CompletedProcess[str]:
    """Return a failed git result for the pinned-revision read."""
    return subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="boom")


def test_an_unreadable_pin_fails_the_contract_in_ci(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A CI run fails when the pin cannot be fetched or read."""
    monkeypatch.setenv("CI", "1")
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "_git", _failed_git)
    with pytest.raises(AssertionError, match="could not be read in CI"):
        _git_show(SETUP_RUST_MANIFEST, EXPECTED_SETUP_RUST_SHA)


def test_an_unreadable_pin_skips_locally_in_a_shallow_checkout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A local shallow clone without network access records a skip."""
    monkeypatch.delenv("CI", raising=False)
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "_git", _failed_git)
    monkeypatch.setattr(module, "_is_shallow_checkout", lambda: True)
    with pytest.raises(pytest.skip.Exception):
        _git_show(SETUP_RUST_MANIFEST, EXPECTED_SETUP_RUST_SHA)
