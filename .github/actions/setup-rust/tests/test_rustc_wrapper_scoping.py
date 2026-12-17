"""Exercise scoped rustc wrappers through Bash and real Cargo builds."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from _rustc_wrapper_scoping_test_support import (
    OBSERVED_CARGO_ENVIRONMENT,
    _build,
    _CargoBuildObservation,
    _read_wrapper_calls,
)
from _rustc_wrapper_scoping_test_support import (
    project as project,
)
from setup_rust_test_helpers import get_step, requires_bash


@pytest.mark.parametrize(
    "managed",
    [False, True],
    ids=["no-workspace-wrapper", "inherited-workspace-wrapper"],
)
def test_fixture_wrapper_forwards_arguments_to_fixture_compiler(
    project: Path, *, managed: bool
) -> None:
    """Qualify the fixture harness's forwarding observer, not a product wrapper.

    Parameters
    ----------
    project : pathlib.Path
        Minimal crate fixture whose parent contains the generated shell doubles.
    managed : bool
        Whether the fixture adds a manager observer before its compiler double.
        This case validates harness wiring, not setup-rust product behaviour.
    """
    compiler = project.parent / "compiler-observer.sh"
    compiler.write_text(
        '#!/usr/bin/env bash\nprintf \'%s\\0\' "$#" "$@" > "$COMPILER_LOG"\n',
        encoding="utf-8",
    )
    compiler.chmod(0o755)
    manager = project.parent / "manager-observer.sh"
    manager.write_text(
        '#!/usr/bin/env bash\nprintf \'%s\\0\' "$#" "$@" > "$MANAGER_LOG"\nexec "$@"\n',
        encoding="utf-8",
    )
    manager.chmod(0o755)
    wrapper = project.parent / "wrapper.sh"
    manager_log = project.parent / "manager.log"
    compiler_log = project.parent / "compiler.log"
    completed = subprocess.run(  # noqa: S603,TID251 - shell-only forwarding doubles never compile.
        [
            requires_bash(),
            "-c",
            'script=$1; shift; exec bash "$script" "$@"',
            "wrapper-test",
            str(wrapper),
            str(compiler),
            "argument with spaces",
            "",
        ],
        env={
            **os.environ,
            "INHERITED_WORKSPACE_WRAPPER": str(manager) if managed else "",
            "WRAPPER_LOG": str(project.parent / "observer.log"),
            "MANAGER_LOG": str(manager_log),
            "COMPILER_LOG": str(compiler_log),
        },
        capture_output=True,
        check=False,
        text=True,
        timeout=10,
    )

    assert completed.returncode == 0, completed.stderr
    expected_arguments = (str(compiler), "argument with spaces", "")
    observed = _read_wrapper_calls(project.parent / "observer.log")
    assert observed == [expected_arguments], (
        "observer must receive each compiler argument, including an empty value"
    )
    compiler_arguments = _read_wrapper_calls(compiler_log)
    assert compiler_arguments == [expected_arguments[1:]], (
        "compiler argv omits the executable element observed by the wrapper"
    )
    if managed:
        assert _read_wrapper_calls(manager_log) == [expected_arguments], (
            "inherited manager must receive the observer's complete argument vector"
        )
    else:
        assert not manager_log.exists(), "unconfigured manager must not be invoked"


def _wrapper_export_script() -> str:
    """Return the repository's setup-rust wrapper-export action fragment."""
    fragment = get_step("Export sccache as the rustc wrapper").get("run")
    assert isinstance(fragment, str), "The wrapper export step must contain Bash"
    return fragment


def _run_wrapper_export(
    tmp_path: Path,
    *,
    wrapper: str | None,
    sccache_path: str | None = "/tools/sccache",
) -> tuple[subprocess.CompletedProcess[str], str, str]:
    """Run the action fragment with controlled GitHub files and wrapper inputs."""
    github_env = tmp_path / "github-env"
    github_output = tmp_path / "github-output"
    github_env.touch()
    github_output.touch()
    environment = {
        **os.environ,
        "GITHUB_ENV": str(github_env),
        "GITHUB_OUTPUT": str(github_output),
    }
    environment.pop("RUSTC_WRAPPER", None)
    environment.pop("SCCACHE_PATH", None)
    if wrapper is not None:
        environment["RUSTC_WRAPPER"] = wrapper
    if sccache_path is not None:
        environment["SCCACHE_PATH"] = sccache_path

    completed = subprocess.run(  # noqa: S603,TID251 - exercise the action fragment.
        [requires_bash(), "-c", _wrapper_export_script()],
        capture_output=True,
        check=False,
        env=environment,
        text=True,
        timeout=10,
    )
    return (
        completed,
        github_env.read_text(encoding="utf-8"),
        github_output.read_text(encoding="utf-8"),
    )


class TestSetupRustWrapperExportBoundary:
    """Check caller-owned wrapper values through the real setup-rust fragment.

    The root-lane case models the empty value supplied to the action by the
    caller; it does not execute ``sudo`` or the assignment that creates that
    environment. The command-scoped case models a value supplied only to this
    action subprocess, not Bash assignment restoration.
    """

    @pytest.mark.parametrize(
        ("wrapper", "sccache_path"),
        [
            ("inherited-wrapper", "/tools/sccache"),
            ("", "/tools/sccache"),
            ("", None),
            ("command-scoped-wrapper", "/tools/sccache"),
        ],
        ids=["inherited", "step-empty", "sudo-env-empty", "command-scoped"],
    )
    def test_action_preserves_a_set_caller_wrapper(
        self,
        tmp_path: Path,
        wrapper: str,
        sccache_path: str | None,
    ) -> None:
        """The action leaves set caller values intact and writes no export.

        Parameters
        ----------
        tmp_path : Path
            Receives fresh GitHub environment and output files.
        wrapper : str
            Value supplied by the caller, including empty values; shell
            assignment mechanics are outside this action-fragment test.
        sccache_path : str or None
            Optional action output used to prove caller precedence is checked first.
        """
        completed, environment_output, action_output = _run_wrapper_export(
            tmp_path, wrapper=wrapper, sccache_path=sccache_path
        )

        assert completed.returncode == 0, completed.stderr
        assert environment_output == "", "A caller wrapper must not be overwritten"
        assert action_output == "state=caller-set\n", (
            "The action must report that the wrapper belongs to its caller"
        )
        assert "metric setup-rust.sccache.wrapper=caller-set" in completed.stdout, (
            "The action must publish the caller-set outcome metric"
        )

    @pytest.mark.parametrize(
        "scoped", [False, True], ids=["workspace-env", "workspace-command-scoped"]
    )
    def test_real_cargo_uses_the_delegating_spy(
        self, project: Path, *, scoped: bool
    ) -> None:
        """Cargo reaches a delegated workspace spy without losing admission.

        Parameters
        ----------
        project : pathlib.Path
            Minimal local crate to compile with Cargo.
        scoped : bool
            Whether the workspace observer is assigned only on the Cargo command.
        """
        observation = _build(project, scoped=scoped)

        _assert_wrapper_observation(observation)


def _assert_wrapper_observation(observation: _CargoBuildObservation) -> None:
    """Assert that real Cargo retained admission settings through the spy."""
    _assert_compiler_arguments(observation.wrapper_calls)
    _assert_compiler_environment(observation)
    _assert_reported_executable(observation)


def _assert_compiler_arguments(calls: tuple[tuple[str, ...], ...]) -> None:
    """Check real Cargo supplied the compiler executable and source separately."""
    assert calls, "Cargo must invoke the workspace observer"
    # Cargo also invokes the wrapper for version and target probes.
    assert any("src/main.rs" in call[1:] for call in calls), (
        "observer must receive rustc executable and source arguments separately"
    )


def _assert_compiler_environment(observation: _CargoBuildObservation) -> None:
    """Check the observer sees inherited admission and target settings."""
    expected_environment = {
        name: os.environ.get(name) for name in OBSERVED_CARGO_ENVIRONMENT
    }
    # Cargo exports its default cache directory to rustc when unset.
    expected_environment["CARGO_HOME"] = os.environ.get(
        "CARGO_HOME", str(Path.home() / ".cargo")
    )
    assert observation.compiler_environments, (
        "the spy must record the child environment"
    )
    expected_environment["CARGO_TARGET_DIR"] = str(observation.target_root)
    if observation.cargo_build_target is not None:
        expected_environment["CARGO_BUILD_TARGET"] = observation.cargo_build_target
    assert all(
        environment == expected_environment
        for environment in observation.compiler_environments
    ), "compiler, rustdoc, Cargo target and cache settings must reach rustc"


def _assert_reported_executable(observation: _CargoBuildObservation) -> None:
    """Check the reported binary exists in Cargo's selected target layout."""
    expected_root = observation.target_root
    if observation.cargo_build_target is not None:
        expected_root /= observation.cargo_build_target
    assert observation.executable_was_file, (
        f"Cargo-reported executable must exist at {observation.executable}"
    )
    assert observation.executable.is_relative_to(expected_root), (
        "Cargo executable must be beneath its selected target root"
    )
