"""Shape tests for the mutation-testing reusable workflows.

The workflows check out their own source into ``workflow-src/`` inside
the caller's workspace. Left there, the checkout pollutes the tree
under test: callers with tree-scanning hygiene tests (manifest sweeps,
file inventories, lint-everything globs) fail their unmutated baseline
on every real run (issue #343). These tests parse both workflows with
PyYAML and pin the corrective invariant: every job that checks out the
workflow repository must relocate it to ``$RUNNER_TEMP`` before any
step consumes it, and every ``WORKFLOW_DIR`` consumer must read the
relocated path.

Setup Rust is referenced remotely by full SHA, so its cache-save post hook
remains under the runner-managed ``_actions`` directory when the checkout is
relocated. The shape contract also prohibits steps from referencing actions
through the moved ``./workflow-src/`` path.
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

WORKFLOWS_DIR = Path(__file__).resolve().parents[2] / ".github" / "workflows"
WORKFLOW_NAMES = ("mutation-cargo.yml", "mutation-mutmut.yml")

CHECKOUT_STEP = "Checkout workflow repository"
RELOCATE_STEP = "Relocate workflow source"
POST_HOOK_SMOKE_WORKFLOW = "test-mutation-cargo-post-hook.yml"

#: Where the workflow repository is checked out inside the caller's workspace.
CHECKOUT_PATH = "./workflow-src"
RELOCATED_DIR_EXPR = "${{ steps.relocate-workflow-source.outputs.workflow_dir }}"
LOCAL_WORKFLOW_SRC_PREFIX = "./workflow-src/"
REMOTE_SETUP_RUST_PREFIX = "leynos/shared-actions/.github/actions/setup-rust@"
REPO_ROOT = Path(__file__).resolve().parents[2]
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


def _jobs(workflow_name: str) -> dict[str, dict[str, object]]:
    """Parse a workflow file and return its jobs mapping."""
    workflow = yaml.safe_load(
        (WORKFLOWS_DIR / workflow_name).read_text(encoding="utf-8")
    )
    jobs = workflow.get("jobs")
    assert isinstance(jobs, dict), f"{workflow_name} must declare a jobs mapping"
    return typ.cast("dict[str, dict[str, object]]", jobs)


def _steps(job: dict[str, object]) -> list[dict[str, object]]:
    """Return a job's step list."""
    steps = job.get("steps")
    assert isinstance(steps, list), "job must declare a steps list"
    return typ.cast("list[dict[str, object]]", steps)


def _step_names(steps: list[dict[str, object]]) -> list[object]:
    """Return the step names in order."""
    return [step.get("name") for step in steps]


def _condition(step: dict[str, object]) -> str:
    """Return a step's condition without its expression wrapper or extra spaces."""
    text = " ".join(str(step.get("if", "")).split())
    inner = text
    if text.startswith("${{"):
        inner = text.removeprefix("${{")
    if inner.endswith("}}"):
        inner = inner.removesuffix("}}")
    return inner.strip()


CALLER_CHECKOUT_STEP = "Checkout caller repository"
SUBMODULES_EXPR = "${{ inputs.submodules }}"


def _workflow_call_inputs(workflow_name: str) -> dict[str, dict[str, object]]:
    """Return a workflow's ``workflow_call`` inputs mapping."""
    workflow = yaml.safe_load(
        (WORKFLOWS_DIR / workflow_name).read_text(encoding="utf-8")
    )
    # PyYAML applies YAML 1.1, where an unquoted `on:` key parses as True.
    triggers = workflow.get("on", workflow.get(True))
    assert isinstance(triggers, dict), f"{workflow_name} must declare triggers"
    call = triggers.get("workflow_call")
    assert isinstance(call, dict), (
        f"{workflow_name} must declare a workflow_call trigger"
    )
    inputs = call.get("inputs")
    assert isinstance(inputs, dict), f"{workflow_name} must declare inputs"
    return typ.cast("dict[str, dict[str, object]]", inputs)


def test_mutation_cargo_declares_submodules_input() -> None:
    """The submodules input is an opt-in string defaulting to ``"false"``.

    ``recursive`` has to remain expressible, so the input is a string rather
    than a boolean. The default must stay the string ``"false"``: a ``true``
    default would start checking out submodules for every existing caller.
    """
    inputs = _workflow_call_inputs("mutation-cargo.yml")
    declaration = inputs.get("submodules")
    assert isinstance(declaration, dict), (
        "mutation-cargo.yml must declare a submodules input"
    )
    assert declaration.get("type") == "string", (
        "submodules must be a string so 'recursive' is accepted"
    )
    assert declaration.get("default") == "false", (
        "submodules default must stay the string 'false' so the input is opt-in"
    )


def test_caller_checkout_forwards_submodules_input() -> None:
    """Every caller checkout in mutation-cargo forwards the submodules input.

    A caller that vendors a build-graph dependency as a git submodule (a
    Cargo path dependency under ``third_party/``, say) needs the submodule
    directory populated for the unmutated baseline to build. The checkout
    defaults to no submodules, so each ``Checkout caller repository`` step
    must forward the ``submodules`` input to ``actions/checkout`` (issue
    #363).
    """
    checkouts = [
        (job_name, step)
        for job_name, job in _jobs("mutation-cargo.yml").items()
        for step in _steps(job)
        if step.get("name") == CALLER_CHECKOUT_STEP
    ]
    assert checkouts, "mutation-cargo.yml must check out the caller repository"
    expected_jobs = {"detect", "mutants"}
    actual_jobs = {job_name for job_name, _ in checkouts}
    assert actual_jobs == expected_jobs, (
        "mutation-cargo.yml caller checkouts must appear in exactly the detect "
        f"and mutants jobs, got {sorted(actual_jobs)!r}"
    )
    for job_name, step in checkouts:
        uses = step.get("uses")
        assert isinstance(uses, str), (
            f"mutation-cargo.yml:{job_name} caller checkout must set `uses`"
        )
        assert uses.startswith("actions/checkout@"), (
            f"mutation-cargo.yml:{job_name} caller checkout must use actions/checkout"
        )
        params = step.get("with")
        assert isinstance(params, dict), (
            f"mutation-cargo.yml:{job_name} caller checkout must set `with`"
        )
        assert params.get("submodules") == SUBMODULES_EXPR, (
            f"mutation-cargo.yml:{job_name} caller checkout must forward "
            f"the submodules input (issue #363), got "
            f"{params.get('submodules')!r}"
        )


def test_cargo_mutants_install_is_locked() -> None:
    """The cargo-mutants install pins its dependency resolution with --locked.

    ``cargo binstall`` falls back to a source build when no prebuilt binary
    matches the runner. Without ``--locked`` that fallback resolves the
    dependency tree to the newest permitted versions and can pull in a
    transitive crate whose MSRV exceeds the pinned nightly toolchain, failing
    the install before any mutant runs (issue #364).
    """
    steps = [
        step
        for job in _jobs("mutation-cargo.yml").values()
        for step in _steps(job)
        if step.get("name") == "Install cargo-mutants"
    ]
    assert steps, "mutation-cargo.yml must install cargo-mutants"
    for step in steps:
        run = step.get("run")
        assert isinstance(run, str), "install step must have a run block"
        binstall_lines = [line for line in run.splitlines() if "cargo binstall" in line]
        assert binstall_lines, "install step must invoke cargo binstall"
        for line in binstall_lines:
            assert "--locked" in line, (
                f"cargo binstall must pass --locked so the source-build "
                f"fallback honours the committed Cargo.lock (issue #364): "
                f"{line.strip()!r}"
            )


@pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
def test_no_step_references_a_relocated_workflow_src_action(
    workflow_name: str,
) -> None:
    """No step invokes a composite action through the relocated checkout.

    A workspace-relative ``uses: ./workflow-src/...`` reference breaks at
    job teardown: the Actions runtime re-resolves the local action's
    ``action.yml`` from that path when running its post hook, but the
    "Relocate workflow source" step has by then moved ``workflow-src`` to
    ``$RUNNER_TEMP``. The post step fails to find the definition and reddens
    an otherwise green run (issue #365). Composite actions with post hooks
    must instead be referenced remotely (pinned by SHA); the runner
    materialises those under its managed ``_actions`` directory, outside the
    caller's workspace and surviving teardown. The checkout root counts too,
    because ``uses: ./workflow-src`` is valid when that directory holds an
    ``action.yml``.
    """
    for job_name, job in _jobs(workflow_name).items():
        for step in _steps(job):
            uses = step.get("uses")
            if not isinstance(uses, str):
                continue
            local_action = uses == CHECKOUT_PATH or uses.startswith(
                LOCAL_WORKFLOW_SRC_PREFIX
            )
            assert not local_action, (
                f"{workflow_name}:{job_name} step {step.get('name')!r} "
                f"references {uses!r}; a workspace-relative workflow-src "
                f"action path breaks its post hook once workflow-src is "
                f"relocated to $RUNNER_TEMP (issue #365). Reference the "
                f"action remotely, pinned by SHA, instead."
            )
    return


def test_mutants_setup_rust_survives_workflow_source_relocation() -> None:
    """Setup Rust is remote, pinned by full SHA, and skipped under act."""
    steps = _steps(_jobs("mutation-cargo.yml")["mutants"])
    names = _step_names(steps)
    assert "Setup Rust" in names, "mutants job must contain a Setup Rust step"
    assert RELOCATE_STEP in names, "mutants job must relocate workflow-src"
    setup_rust = steps[names.index("Setup Rust")]
    uses = setup_rust.get("uses")

    assert isinstance(uses, str)
    assert re.fullmatch(
        rf"{re.escape(REMOTE_SETUP_RUST_PREFIX)}[0-9a-f]{{40}}", uses
    ), "mutants:Setup Rust must use the remote action pinned by a full SHA"
    assert setup_rust.get("if") == "${{ env.ACT != 'true' }}"

    relocate = steps[names.index(RELOCATE_STEP)]
    run = relocate.get("run")
    assert isinstance(run, str)
    assert '"${RUNNER_TEMP}/workflow-src"' in run


def test_hosted_post_hook_smoke_uses_the_same_setup_rust_pin() -> None:
    """The hosted teardown smoke test exercises the production action pin."""
    mutants_steps = _steps(_jobs("mutation-cargo.yml")["mutants"])
    mutants_setup = next(
        step for step in mutants_steps if step.get("name") == "Setup Rust"
    )
    smoke_steps = _steps(_jobs(POST_HOOK_SMOKE_WORKFLOW)["post-hook"])
    smoke_setup = next(step for step in smoke_steps if step.get("name") == "Setup Rust")
    smoke_names = _step_names(smoke_steps)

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
    steps = _steps(_jobs(POST_HOOK_SMOKE_WORKFLOW)["post-hook"])
    setup_rust = next(step for step in steps if step.get("name") == "Setup Rust")
    inputs = setup_rust.get("with")

    assert isinstance(inputs, dict)
    assert inputs.get("cache-provider") == "github"
    assert inputs.get("save-cache") == "true"


def _setup_rust_steps() -> list[dict[str, object]]:
    """Return every Setup Rust step in the mutation and smoke workflows."""
    steps = [
        *_steps(_jobs("mutation-cargo.yml")["mutants"]),
        *_steps(_jobs(POST_HOOK_SMOKE_WORKFLOW)["post-hook"]),
    ]
    setup_rust_steps = [step for step in steps if step.get("name") == "Setup Rust"]
    assert len(setup_rust_steps) == 2, "both workflows must run Setup Rust"
    return setup_rust_steps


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


@pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
def test_every_workflow_checkout_is_followed_by_relocation(
    workflow_name: str,
) -> None:
    """Each job checking out workflow-src relocates it out of the workspace."""
    for job_name, job in _jobs(workflow_name).items():
        steps = _steps(job)
        names = _step_names(steps)
        if CHECKOUT_STEP not in names:
            continue
        assert RELOCATE_STEP in names, (
            f"{workflow_name}:{job_name} checks out the workflow repository "
            f"but never relocates it; the checkout pollutes the caller's "
            f"tree during mutation runs (issue #343)"
        )
        assert names.index(RELOCATE_STEP) > names.index(CHECKOUT_STEP), (
            f"{workflow_name}:{job_name} must relocate workflow-src after "
            f"checking it out"
        )
        relocate = steps[names.index(RELOCATE_STEP)]
        run = relocate.get("run")
        assert isinstance(run, str), (
            f"{workflow_name}:{job_name} relocation step must have a run block"
        )
        assert '"${RUNNER_TEMP}/workflow-src"' in run, (
            f"{workflow_name}:{job_name} relocation must move workflow-src "
            f"to $RUNNER_TEMP, outside the caller's workspace"
        )


@pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
def test_workflow_dir_consumers_read_the_relocated_path(
    workflow_name: str,
) -> None:
    """Steps after relocation take WORKFLOW_DIR from the relocation output."""
    for job_name, job in _jobs(workflow_name).items():
        steps = _steps(job)
        names = _step_names(steps)
        if RELOCATE_STEP not in names:
            continue
        relocate_index = names.index(RELOCATE_STEP)
        consumers = [
            (step.get("name"), typ.cast("dict[str, object]", step.get("env", {})))
            for step in steps[relocate_index + 1 :]
            if isinstance(step.get("env"), dict) and "WORKFLOW_DIR" in step["env"]
        ]
        assert consumers, (
            f"{workflow_name}:{job_name} relocates workflow-src but no later "
            f"step consumes WORKFLOW_DIR; the relocation step is vestigial"
        )
        for step_name, env in consumers:
            assert env["WORKFLOW_DIR"] == RELOCATED_DIR_EXPR, (
                f"{workflow_name}:{job_name} step {step_name!r} must take "
                f"WORKFLOW_DIR from the relocation step's output, got "
                f"{env['WORKFLOW_DIR']!r}"
            )


PREFLIGHT_STEP = "Validate mutation environment"
PREFLIGHT_UPLOAD_STEP = "Upload mutation preflight diagnostics"
PREFLIGHT_LANES = {"mutation-mutmut.yml": "mutmut", "mutation-cargo.yml": "cargo"}

#: The caller input naming the project's own interpreter. It must be a caller
#: input rather than the helper interpreter: the native phase judges a declared
#: support range against the interpreter the project runs under.
PREFLIGHT_PROJECT_PYTHON = {
    "mutation-mutmut.yml": "${{ inputs.python-version }}",
    "mutation-cargo.yml": "${{ inputs.project-python }}",
}

#: The exact gate each lane puts on its preflight and on its diagnostics
#: upload, as ``(preflight, upload)``. mutmut detects changes first, so it
#: validates only a diff that exists; cargo validates per shard and has no
#: change-detection step. The upload is unconditional on the preflight result
#: but still follows the caller's opt-in, because a phase envelope is what
#: explains a failed preflight.
PREFLIGHT_CONDITIONS = {
    "mutation-mutmut.yml": (
        "inputs.preflight && steps.detect.outputs.has_changes == 'true'",
        "always() && inputs.preflight && steps.detect.outputs.has_changes == 'true'",
    ),
    "mutation-cargo.yml": ("inputs.preflight", "always() && inputs.preflight"),
}


def _workflow(workflow_name: str) -> dict[str, object]:
    """Parse a workflow file and return its document."""
    document = yaml.safe_load(
        (WORKFLOWS_DIR / workflow_name).read_text(encoding="utf-8")
    )
    assert isinstance(document, dict), f"{workflow_name} must parse as a mapping"
    return typ.cast("dict[str, object]", document)


class TestAllowNoMutants:
    """The opt-out must reach the script, not merely exist.

    An input declared but never passed through would leave the workflow
    looking configurable while every caller got the default, which is the
    failure mode a shape test is for.
    """

    def test_the_workflow_declares_the_opt_out(self) -> None:
        """The caller needs a way to say an empty run is expected."""
        workflow = yaml.safe_load(
            (WORKFLOWS_DIR / "mutation-cargo.yml").read_text(encoding="utf-8")
        )
        triggers = workflow.get("on", workflow.get(True))
        inputs = triggers["workflow_call"]["inputs"]

        assert "allow-no-mutants" in inputs, (
            "mutation-cargo.yml must expose allow-no-mutants; without it a "
            "caller that legitimately has nothing to mutate cannot say so"
        )
        assert inputs["allow-no-mutants"].get("default") is False, (
            "allow-no-mutants must default to false, or the fail-closed "
            "behaviour is opt-in and the vacuous pass survives"
        )

    def test_the_run_step_passes_the_opt_out_to_the_script(self) -> None:
        """The environment variable the script reads must be set."""
        workflow = yaml.safe_load(
            (WORKFLOWS_DIR / "mutation-cargo.yml").read_text(encoding="utf-8")
        )
        run_steps = [
            step
            for job in workflow["jobs"].values()
            for step in _steps(job)
            if step.get("name") == "Run mutation testing"
        ]
        assert run_steps, "mutation-cargo.yml must have a 'Run mutation testing' step"

        for step in run_steps:
            env = step.get("env") or {}
            assert "INPUT_ALLOW_NO_MUTANTS" in env, (
                "the run step must pass INPUT_ALLOW_NO_MUTANTS; the script "
                "reads the opt-out from the environment and nowhere else"
            )
            assert "inputs.allow-no-mutants" in env["INPUT_ALLOW_NO_MUTANTS"], (
                "INPUT_ALLOW_NO_MUTANTS must carry the caller's input, got "
                f"{env['INPUT_ALLOW_NO_MUTANTS']!r}"
            )

    def test_the_summary_step_also_receives_the_opt_out(self) -> None:
        """The aggregate check lives in the summary job and needs it too.

        An individual empty shard is exempt, so the only place that can
        see an all-empty run is the job holding every shard at once.
        """
        workflow = yaml.safe_load(
            (WORKFLOWS_DIR / "mutation-cargo.yml").read_text(encoding="utf-8")
        )
        summary_steps = [
            step
            for job in workflow["jobs"].values()
            for step in _steps(job)
            if step.get("name") == "Post summary"
        ]
        assert summary_steps, "mutation-cargo.yml must have a 'Post summary' step"

        for step in summary_steps:
            env = step.get("env") or {}
            assert "INPUT_ALLOW_NO_MUTANTS" in env, (
                "the summary step must pass INPUT_ALLOW_NO_MUTANTS, or the "
                "aggregate check cannot honour the caller's opt-out"
            )
            assert "inputs.allow-no-mutants" in env["INPUT_ALLOW_NO_MUTANTS"], (
                "the summary step must pass the caller's input rather than a "
                f"literal, got {env['INPUT_ALLOW_NO_MUTANTS']!r}; a hard-coded "
                f"false would fail an empty aggregate run the caller allowed"
            )


class TestPreflightWiring:
    """The environment preflight must run, and run before the work it guards.

    The helper is only worth having if the workflow actually calls it, with the
    lane it belongs to, from the relocated workflow checkout, and before the
    step that enumerates mutants. An input declared but never passed through
    would leave every caller on the default, which is the failure this class
    exists to catch.
    """

    @pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
    def test_the_workflow_declares_the_opt_in(self, workflow_name: str) -> None:
        """A caller opts in explicitly; the check is not imposed unannounced."""
        workflow = _workflow(workflow_name)
        triggers = typ.cast("dict[str, object]", workflow.get("on", workflow.get(True)))
        inputs = typ.cast(
            "dict[str, object]",
            typ.cast("dict[str, object]", triggers["workflow_call"])["inputs"],
        )

        assert "preflight" in inputs, (
            f"{workflow_name} must expose preflight; without it no caller can "
            f"validate its mutation environment"
        )
        assert (
            typ.cast("dict[str, object]", inputs["preflight"]).get("default") is False
        ), (
            "preflight must default to false, or every existing caller starts "
            "running a check it has not declared requirements for"
        )

    @pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
    def test_the_preflight_runs_before_the_mutation_run(
        self, workflow_name: str
    ) -> None:
        """Every job that mutates also validates first, and names its lane."""
        jobs = _jobs(workflow_name)
        mutation_jobs = [
            job_name
            for job_name, job in jobs.items()
            if "Run mutation testing" in _step_names(_steps(job))
        ]
        assert mutation_jobs, f"{workflow_name} never runs mutation testing"
        for job_name in mutation_jobs:
            steps = _steps(jobs[job_name])
            names = _step_names(steps)
            assert PREFLIGHT_STEP in names, (
                f"{workflow_name}:{job_name} mutates without validating the "
                f"environment first; one wired job must not mask this one"
            )
            assert names.index(PREFLIGHT_STEP) < names.index("Run mutation testing"), (
                f"{workflow_name}:{job_name} must validate before enumerating "
                f"mutants, or the failure it exists to prevent has already "
                f"happened"
            )
            step = steps[names.index(PREFLIGHT_STEP)]
            env = typ.cast("dict[str, object]", step.get("env") or {})
            assert env.get("INPUT_LANE") == PREFLIGHT_LANES[workflow_name], (
                f"{workflow_name}:{job_name} must declare the lane it belongs "
                f"to, got {env.get('INPUT_LANE')!r}"
            )
            assert env.get("WORKFLOW_DIR") == RELOCATED_DIR_EXPR, (
                f"{workflow_name}:{job_name} must read the helper from the "
                f"relocated workflow checkout"
            )
            wanted_python = PREFLIGHT_PROJECT_PYTHON[workflow_name]
            assert env.get("INPUT_PROJECT_PYTHON") == wanted_python, (
                f"{workflow_name}:{job_name} must pass the caller's project "
                f"interpreter ({wanted_python}), got "
                f"{env.get('INPUT_PROJECT_PYTHON')!r}; the native phase cannot "
                f"judge a support range without it"
            )
            assert "mutation_preflight.py" in str(step.get("run")), (
                f"{workflow_name}:{job_name} preflight does not invoke the helper"
            )
            expected, _ = PREFLIGHT_CONDITIONS[workflow_name]
            assert _condition(step) == expected, (
                f"{workflow_name}:{job_name} preflight condition must be "
                f"{expected!r}, got {_condition(step)!r}; a negated opt-in or a "
                f"step that can never run would leave the check unenforced"
            )

    @pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
    def test_a_failed_preflight_still_publishes_its_diagnostics(
        self, workflow_name: str
    ) -> None:
        """The phase envelope is the artefact that explains a failed preflight."""
        _, expected = PREFLIGHT_CONDITIONS[workflow_name]
        guarded = [
            (job_name, _steps(job))
            for job_name, job in _jobs(workflow_name).items()
            if PREFLIGHT_STEP in _step_names(_steps(job))
        ]
        assert guarded, f"{workflow_name} never runs the environment preflight"
        for job_name, steps in guarded:
            uploads = [
                step for step in steps if step.get("name") == PREFLIGHT_UPLOAD_STEP
            ]
            assert uploads, (
                f"{workflow_name}:{job_name} must upload its own preflight "
                f"diagnostics; an upload in another job cannot explain this "
                f"job's failed preflight"
            )
            for step in uploads:
                condition = _condition(step)
                assert condition == expected, (
                    f"{workflow_name}:{job_name} preflight upload condition must "
                    f"be {expected!r}, got {condition!r}; the envelope must "
                    f"survive a failed preflight and stay off when the caller "
                    f"did not opt in"
                )

    @pytest.mark.parametrize("workflow_name", WORKFLOW_NAMES)
    def test_a_missing_diagnostics_directory_fails_the_upload(
        self, workflow_name: str
    ) -> None:
        """An absent artefact must fail, not pass as nothing to publish."""
        guarded = [
            (job_name, _steps(job))
            for job_name, job in _jobs(workflow_name).items()
            if PREFLIGHT_STEP in _step_names(_steps(job))
        ]
        assert guarded, f"{workflow_name} never runs the environment preflight"
        for job_name, steps in guarded:
            uploads = [
                step for step in steps if step.get("name") == PREFLIGHT_UPLOAD_STEP
            ]
            assert uploads, (
                f"{workflow_name}:{job_name} must upload its preflight diagnostics"
            )
            for step in uploads:
                upload_with = typ.cast("dict[str, object]", step.get("with") or {})
                assert upload_with.get("if-no-files-found") == "error", (
                    f"{workflow_name}:{job_name} must fail when the diagnostics "
                    f"directory is absent, got "
                    f"{upload_with.get('if-no-files-found')!r}; a warning would "
                    f"leave a failed preflight with no evidence and a green upload"
                )
