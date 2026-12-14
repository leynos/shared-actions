"""Contracts for the mutation job's own prerequisite installs.

The reusable workflow owns the mutants job, so a caller job cannot place a
binary on that job's PATH and cannot prepare its Python environment. A caller
whose baseline parses the Makefile therefore needs the workflow itself to
install the parser, and a caller whose baseline spawns a nested ``uv`` or
``python`` needs the workflow itself to make the pinned mutmut resolvable
from that child.

These contracts pin the two default-off opt-ins that supply those
prerequisites and the order in which they run relative to the preflight.
The workflow-wiring cases read the parsed workflow, so a renamed step or a
reordered job fails here rather than in a scheduled run. The shell-body
cases go further: they run the ``Prepare mutation library path`` body under
bash with a stub ``uv``, so the lockfile switch, the ``PYTHONPATH``
concatenation, and the missing-site-packages failure are exercised as
behaviour rather than matched as text.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import typing as typ
from pathlib import Path

import pytest
from _mutation_workflow_test_support import (
    WORKFLOW_NAMES,
    WORKFLOWS_DIR,
    condition,
    jobs,
    step_names,
    steps,
    workflow,
)

pytestmark = pytest.mark.skipif(
    not all((WORKFLOWS_DIR / name).exists() for name in WORKFLOW_NAMES),
    reason="workflow files not present in this working copy (e.g. inside "
    "mutmut's mutants/ sandbox, which does not copy .github/)",
)

MUTMUT_WORKFLOW = "mutation-mutmut.yml"
MUTANTS_JOB = "mutants"
INSTALL_MAKEUTIL_STEP = "Install makeutil"
PREPARE_ENVIRONMENT_STEP = "Prepare mutation library path"
PREFLIGHT_STEP = "Validate mutation environment"
MUTATION_STEP = "Run mutation testing"

#: Prefix of the install-makeutil composite action. The pin is asserted by
#: shape rather than by SHA: the action is versioned by tag like every other
#: composite action in this repository, and Dependabot owns the SHA value.
INSTALL_MAKEUTIL_PREFIX = "leynos/shared-actions/.github/actions/install-makeutil@"


def _mutants_steps() -> list[dict[str, object]]:
    """Return the mutants job's steps in declaration order."""
    return steps(jobs(MUTMUT_WORKFLOW)[MUTANTS_JOB])


def _named_steps() -> dict[str, dict[str, object]]:
    """Return the mutants job's steps keyed by name."""
    return {
        typ.cast("str", step["name"]): step
        for step in _mutants_steps()
        if "name" in step
    }


def _workflow_call_inputs() -> dict[str, dict[str, object]]:
    """Return the reusable workflow's declared inputs."""
    document = workflow(MUTMUT_WORKFLOW)
    triggers = typ.cast("dict[str, object]", document.get("on", document.get(True)))
    call = typ.cast("dict[str, object]", triggers["workflow_call"])
    return typ.cast("dict[str, object]", call["inputs"])


def _declared_run(step: dict[str, object]) -> str:
    """Return a step's shell body."""
    run = step.get("run")
    assert isinstance(run, str), "the step must declare a run body"
    return run


#: A stub ``uv`` that records each invocation as a JSON line holding the full
#: argv and the ``UV_PROJECT_ENVIRONMENT`` it received. On ``sync`` it creates
#: the site-packages directory *under that variable*, so the test proves the
#: body both sets the variable and looks the directory up from it rather than
#: from a hard-coded path. ``STUB_MAKE_SITE_PACKAGES=0`` omits the directory so
#: a test can exercise the failure branch.
_STUB_UV = """\
#!/usr/bin/env python3
import json
import os
import pathlib
import sys

record = {
    "argv": sys.argv[1:],
    "uv_project_environment": os.environ.get("UV_PROJECT_ENVIRONMENT"),
}
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as handle:
    handle.write(json.dumps(record) + "\\n")

if sys.argv[1:2] == ["sync"] and os.environ.get("STUB_MAKE_SITE_PACKAGES", "1") == "1":
    environment = os.environ["UV_PROJECT_ENVIRONMENT"]
    pathlib.Path(environment, "lib", "python3.13", "site-packages").mkdir(
        parents=True, exist_ok=True
    )
"""


class _PreparedStepRun:
    """One executed ``Prepare mutation library path`` body and its traces."""

    def __init__(
        self,
        completed: subprocess.CompletedProcess[str],
        uv_calls: list[dict[str, object]],
        github_env: str,
    ) -> None:
        """Store the process result, the recorded uv calls, and GITHUB_ENV."""
        self.completed = completed
        self.uv_calls = uv_calls
        self.github_env = github_env

    def call(self, subcommand: str) -> dict[str, object]:
        """Return the single recorded call whose argv starts with ``subcommand``."""
        matches = [
            call
            for call in self.uv_calls
            if typ.cast("list[str]", call["argv"])[:1] == [subcommand]
        ]
        assert len(matches) == 1, (
            f"preparation must invoke `uv {subcommand}` exactly once, got "
            f"{self.uv_calls!r}"
        )
        return matches[0]

    def sync_argv(self) -> list[str]:
        """Return the recorded ``uv sync`` argv."""
        return typ.cast("list[str]", self.call("sync")["argv"])


def _run_prepare_step(
    tmp_path: Path,
    *,
    has_lockfile: bool,
    existing_pythonpath: str = "",
    make_site_packages: bool = True,
) -> _PreparedStepRun:
    """Execute the real preparation body under bash with a stub ``uv``.

    The body is the workflow's own ``run`` text, so the assertion is about the
    shipped shell, not a copy of it. ``RUNNER_TEMP`` points at a temporary
    tree, ``GITHUB_ENV`` at a file the body appends to, and the stub ``uv``
    records the argv it was given.
    """
    run = _declared_run(_named_steps()[PREPARE_ENVIRONMENT_STEP])
    bash_path = shutil.which("bash")
    if bash_path is None:
        pytest.skip("the preparation body is POSIX shell; bash is unavailable here")
    tmp_path.mkdir(parents=True, exist_ok=True)
    work = tmp_path / "repo"
    work.mkdir()
    if has_lockfile:
        (work / "uv.lock").write_text("", encoding="utf-8")
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "uv"
    stub.write_text(_STUB_UV, encoding="utf-8")
    stub.chmod(0o755)
    stub_log = tmp_path / "uv-calls.txt"
    stub_log.write_text("", encoding="utf-8")
    # The body appends its own PYTHONPATH line; seeding the file would make a
    # pre-existing value look preserved for the wrong reason, so it starts
    # empty and the pre-existing entry is carried on the process PYTHONPATH.
    github_env = tmp_path / "github_env"
    github_env.write_text("", encoding="utf-8")
    environment = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_ENV": str(github_env),
        "MUTMUT_VERSION": "3.8.1",
        "STUB_LOG": str(stub_log),
        "STUB_MAKE_SITE_PACKAGES": "1" if make_site_packages else "0",
        # The body writes PYTHONPATH with `+=`, so seed this shell's value to
        # prove a pre-existing entry survives.
        "PYTHONPATH": existing_pythonpath,
    }
    # The body under test is a fixed bash argv, not untrusted input; bash's
    # absolute path is resolved above so there is no partial-path lookup.
    completed = subprocess.run(  # noqa: S603, TID251
        [bash_path, "-c", run],
        cwd=work,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    calls = [
        typ.cast("dict[str, object]", json.loads(line))
        for line in stub_log.read_text(encoding="utf-8").splitlines()
        if line
    ]
    return _PreparedStepRun(completed, calls, github_env.read_text(encoding="utf-8"))


class TestMakeutilOptIn:
    """The Makefile parser must be installed by the job that needs it."""

    def test_the_reusable_workflow_declares_the_opt_in_default_off(self) -> None:
        """A caller that needs the parser must be able to ask for it."""
        inputs = _workflow_call_inputs()

        assert "install-makeutil" in inputs, (
            "mutation-mutmut.yml must expose install-makeutil; the workflow "
            "owns the mutants job, so no caller job can supply the binary"
        )
        declared = typ.cast("dict[str, object]", inputs["install-makeutil"])
        assert declared.get("type") == "boolean", (
            "install-makeutil must be a boolean, so an unset or misspelt value "
            f"cannot read as a truthy string, got {declared.get('type')!r}"
        )
        assert declared.get("default") is False, (
            "install-makeutil must default to false, or every existing caller "
            "starts installing a tool it never asked for"
        )

    def test_the_installer_runs_before_the_preflight(self) -> None:
        """The checker must see the tool the installer placed on PATH."""
        names = step_names(_mutants_steps())

        assert INSTALL_MAKEUTIL_STEP in names, (
            "the mutants job must install makeutil when the caller opts in"
        )
        assert names.index(INSTALL_MAKEUTIL_STEP) < names.index(PREFLIGHT_STEP), (
            "install-makeutil must run before the preflight; a preflight that "
            "ran first would report a command as missing that the job then "
            "installs, which is the ordering this opt-in exists to fix"
        )
        assert names.index(INSTALL_MAKEUTIL_STEP) < names.index(MUTATION_STEP), (
            "the parser must be installed before the mutation run"
        )

    def test_the_installer_is_gated_on_the_opt_in_and_on_changes(self) -> None:
        """Nothing is installed for a caller that did not opt in, or a quiet day."""
        gate = condition(_named_steps()[INSTALL_MAKEUTIL_STEP])

        assert "inputs.install-makeutil" in gate, (
            f"the install must be gated on the opt-in, got {gate!r}"
        )
        assert "steps.detect.outputs.has_changes == 'true'" in gate, (
            "the install must be skipped when change detection found nothing, "
            f"so a quiet scheduled day costs no download, got {gate!r}"
        )

    def test_the_installer_uses_the_pinned_composite_action(self) -> None:
        """The install goes through the repository's own pinned action."""
        step = _named_steps()[INSTALL_MAKEUTIL_STEP]
        uses = step.get("uses")

        assert isinstance(uses, str), "the installer must reference an action"
        assert uses.startswith(INSTALL_MAKEUTIL_PREFIX), (
            "the installer must be the shared install-makeutil action, so the "
            f"binary is digest-verified the same way every caller's is, got {uses!r}"
        )
        suffix = uses.removeprefix(INSTALL_MAKEUTIL_PREFIX)
        assert len(suffix) == 40, (
            f"the action must be pinned to a full 40-character SHA, got {suffix!r}"
        )
        assert all(character in "0123456789abcdef" for character in suffix), (
            f"the pin must be lowercase hexadecimal, got {suffix!r}"
        )
        inputs = typ.cast("dict[str, object]", step.get("with") or {})
        assert inputs.get("bin-dir") == "${{ runner.temp }}/makeutil/bin", (
            "the installer must target a RUNNER_TEMP directory it then adds to "
            "GITHUB_PATH, so the binary is not hidden under the runner's home "
            f"and the job's PATH is deterministic, got {inputs.get('bin-dir')!r}"
        )


class TestPreparedEnvironmentOptIn:
    """The pinned mutmut must reach a nested process the baseline spawns."""

    def test_the_reusable_workflow_declares_the_opt_in_default_off(self) -> None:
        """A caller whose baseline spawns `uv` must be able to ask for it."""
        inputs = _workflow_call_inputs()

        assert "prepare-environment" in inputs, (
            "mutation-mutmut.yml must expose prepare-environment; without it a "
            "nested `uv run` builds an environment that lacks mutmut and the "
            "baseline fails before a mutant is enumerated"
        )
        declared = typ.cast("dict[str, object]", inputs["prepare-environment"])
        assert declared.get("type") == "boolean", (
            f"prepare-environment must be a boolean, got {declared.get('type')!r}"
        )
        assert declared.get("default") is False, (
            "prepare-environment must default to false, so an existing caller "
            "keeps the plain `uv run --with` contract"
        )

    def test_preparation_installs_the_project_then_the_pinned_mutmut(self) -> None:
        """The library directory holds the caller's deps and the pinned release."""
        run = _declared_run(_named_steps()[PREPARE_ENVIRONMENT_STEP])
        sync_index = run.find("uv sync")
        install_index = run.find("uv pip install")

        assert sync_index != -1, (
            "preparation must sync the caller's project dependencies, or the "
            "baseline cannot import the third-party packages it needs"
        )
        assert install_index != -1, (
            "preparation must install the pinned mutmut into that environment"
        )
        assert sync_index < install_index, (
            "the dependency sync must run before the mutmut install; `uv sync` "
            "prunes anything the project did not declare, so installing first "
            "would leave the environment without mutmut"
        )
        assert "mutmut==${MUTMUT_VERSION}" in run, (
            f"the install must use the caller's pinned mutmut release, got:\n{run}"
        )

    def test_preparation_does_not_install_the_package_under_test(
        self, tmp_path: Path
    ) -> None:
        """The executed sync must skip the project, or it could shadow the sandbox."""
        run = _run_prepare_step(tmp_path, has_lockfile=False)

        assert run.completed.returncode == 0, run.completed.stderr
        assert "--no-install-project" in run.sync_argv(), (
            "the sync must pass --no-install-project, or the library directory "
            "would carry an unmutated copy of the package under test that a "
            f"PYTHONPATH entry could shadow the sandbox with, got {run.sync_argv()!r}"
        )

    def test_preparation_publishes_pythonpath_and_keeps_the_existing_value(
        self, tmp_path: Path
    ) -> None:
        """The executed step appends a PYTHONPATH entry without dropping the old one."""
        seeded = "/caller/site-packages"
        run = _run_prepare_step(
            tmp_path, has_lockfile=False, existing_pythonpath=seeded
        )

        assert run.completed.returncode == 0, run.completed.stderr
        published = [
            line
            for line in run.github_env.splitlines()
            if line.startswith("PYTHONPATH=")
        ]
        assert len(published) == 1, (
            f"the step must publish exactly one PYTHONPATH line, got {run.github_env!r}"
        )
        value = published[0].removeprefix("PYTHONPATH=")
        # The body joins with a literal `:` (`${site}:${PYTHONPATH}`), so assert
        # on the string shape rather than splitting on `os.pathsep`: a Windows
        # drive-letter colon would otherwise split the site-packages path.
        assert "site-packages" in value, (
            f"the published PYTHONPATH must include the library site-packages, "
            f"got {value!r}"
        )
        assert value.endswith(f":{seeded}"), (
            "the published PYTHONPATH must keep the caller's existing entry "
            f"after the library path, got {value!r}"
        )

    def test_preparation_never_exports_a_project_environment(
        self, tmp_path: Path
    ) -> None:
        """A caller's own `uv sync` must not be able to prune the prepared files."""
        run = _run_prepare_step(tmp_path, has_lockfile=True)

        assert run.completed.returncode == 0, run.completed.stderr
        assert "UV_PROJECT_ENVIRONMENT=" not in run.github_env, (
            "the step must not publish UV_PROJECT_ENVIRONMENT to later steps; a "
            "caller's own `uv sync` would honour it and prune the pinned mutmut, "
            f"got {run.github_env!r}"
        )

    def test_preparation_keeps_the_library_outside_the_checkout(
        self, tmp_path: Path
    ) -> None:
        """The executed step builds its library under RUNNER_TEMP, not the repo."""
        run = _run_prepare_step(tmp_path, has_lockfile=False)
        sync_argv = run.sync_argv()

        assert run.completed.returncode == 0, run.completed.stderr
        # The environment path is passed through UV_PROJECT_ENVIRONMENT on the
        # sync invocation; it must sit under RUNNER_TEMP, not the checkout.
        assert (tmp_path / "runner-temp" / "mutation-libraries").is_dir(), (
            "the library must be created under RUNNER_TEMP; mutmut copies the "
            "working tree, so a project-relative library would be copied into "
            f"mutants/ and mutated as source, sync argv was {sync_argv!r}"
        )
        assert not (tmp_path / "repo" / "mutation-libraries").exists(), (
            "the library must not be created inside the checkout"
        )

    def test_preparation_respects_a_caller_lockfile(self, tmp_path: Path) -> None:
        """The executed sync passes --locked only when a uv.lock is committed."""
        with_lock = _run_prepare_step(tmp_path / "with", has_lockfile=True)
        without_lock = _run_prepare_step(tmp_path / "without", has_lockfile=False)

        assert with_lock.completed.returncode == 0, with_lock.completed.stderr
        assert without_lock.completed.returncode == 0, without_lock.completed.stderr
        assert "--locked" in with_lock.sync_argv(), (
            "a committed uv.lock must make the sync authoritative with --locked, "
            f"got {with_lock.sync_argv()!r}"
        )
        assert "--locked" not in without_lock.sync_argv(), (
            "without a uv.lock the sync must not pass --locked, or uv refuses to "
            f"resolve, got {without_lock.sync_argv()!r}"
        )

    def test_preparation_targets_one_environment_for_sync_and_install(
        self, tmp_path: Path
    ) -> None:
        """Both ``uv sync`` and ``uv pip install`` target the RUNNER_TEMP library.

        The sync must carry ``UV_PROJECT_ENVIRONMENT`` and the install must name
        the same directory with ``--python``, or the pinned mutmut lands
        somewhere the site-packages lookup never sees.
        """
        run = _run_prepare_step(tmp_path, has_lockfile=False)
        # The body builds ``${RUNNER_TEMP}/mutation-libraries`` with a literal
        # slash, while ``str(Path(...))`` uses backslashes on Windows; compare
        # the resolved paths so the separator form does not matter.
        library = (tmp_path / "runner-temp" / "mutation-libraries").resolve()

        assert run.completed.returncode == 0, run.completed.stderr
        sync_env = run.call("sync")["uv_project_environment"]
        assert isinstance(sync_env, str), (
            f"uv sync did not receive UV_PROJECT_ENVIRONMENT, got {sync_env!r}"
        )
        assert Path(sync_env).resolve() == library, (
            "uv sync must run with UV_PROJECT_ENVIRONMENT pointing at the "
            f"RUNNER_TEMP library, got {sync_env!r}"
        )
        install_argv = typ.cast("list[str]", run.call("pip")["argv"])
        assert "--python" in install_argv, (
            "the pip install must name its interpreter with --python, got "
            f"{install_argv!r}"
        )
        python_value = install_argv[install_argv.index("--python") + 1]
        assert Path(python_value).resolve() == library, (
            "uv pip install must target the same library the sync built, got "
            f"{python_value!r}"
        )
        assert "mutmut==3.8.1" in install_argv, (
            f"the install must pin the caller's mutmut release, got {install_argv!r}"
        )

    def test_preparation_fails_when_no_site_packages_is_created(
        self, tmp_path: Path
    ) -> None:
        """A stub producing no site-packages must fail, not pass silently."""
        run = _run_prepare_step(tmp_path, has_lockfile=False, make_site_packages=False)

        assert run.completed.returncode != 0, (
            "the step must fail when no site-packages exists, or a broken "
            f"install would publish an empty PYTHONPATH, got {run.github_env!r}"
        )
        assert "no site-packages" in run.completed.stderr, (
            f"the failure must name the missing directory, got {run.completed.stderr!r}"
        )

    def test_preparation_runs_before_the_preflight_and_the_run(self) -> None:
        """The checked environment is the environment the run uses."""
        names = step_names(_mutants_steps())

        assert names.index(PREPARE_ENVIRONMENT_STEP) < names.index(PREFLIGHT_STEP), (
            "preparation must precede the preflight, which checks the "
            "environment the run will actually use"
        )
        assert names.index(PREPARE_ENVIRONMENT_STEP) < names.index(MUTATION_STEP), (
            "preparation must precede the mutation run"
        )

    def test_preparation_is_gated_on_the_opt_in_and_on_changes(self) -> None:
        """Nothing is prepared for a caller that did not opt in, or a quiet day."""
        gate = condition(_named_steps()[PREPARE_ENVIRONMENT_STEP])

        assert "inputs.prepare-environment" in gate, (
            f"preparation must be gated on the opt-in, got {gate!r}"
        )
        assert "steps.detect.outputs.has_changes == 'true'" in gate, (
            "preparation must be skipped when change detection found nothing, "
            f"so a quiet scheduled day pays no sync, got {gate!r}"
        )


def test_the_default_off_route_keeps_the_plain_with_contract() -> None:
    """With neither opt-in, the job describes the original workflow.

    The two new steps are additive: a caller that sets neither input must
    still get the `uv run --with mutmut==<pin>` boundary, so this asserts the
    run step never grew a dependency on either prepared environment.
    """
    steps_by_name = _named_steps()
    mutation_env = typ.cast(
        "dict[str, object]", steps_by_name[MUTATION_STEP].get("env") or {}
    )

    assert "UV_PROJECT_ENVIRONMENT" not in mutation_env, (
        "the run step must not hard-code a prepared environment; the default "
        "route takes its environment from the caller's `uv run`"
    )
    assert "UV_NO_SYNC" not in mutation_env, (
        "the run step must not hard-code the no-sync switch; only the "
        "preparation step's opt-in publishes it"
    )
