"""Exercise scoped rustc wrappers through Bash and real Cargo builds."""

from __future__ import annotations

import os
import re
import shlex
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
from setup_rust_test_helpers import requires_bash


@pytest.mark.parametrize(
    "managed",
    [False, True],
    ids=["no-workspace-wrapper", "inherited-workspace-wrapper"],
)
def test_spy_delegates_without_replacing_the_compiler(
    project: Path, *, managed: bool
) -> None:
    """The observer delegates its full argument vector to each compiler step.

    Parameters
    ----------
    project : pathlib.Path
        Minimal crate fixture whose parent contains the generated shell doubles.
    managed : bool
        Whether to add an inherited workspace wrapper between the observer and
        the compiler.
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


def _documented_wrapper_opt_outs() -> tuple[str, str]:
    """Read and validate the documented step and root-lane opt-out forms."""
    readme = Path(__file__).parents[1] / "README.md"
    documentation = readme.read_text(encoding="utf-8")
    step_value = re.search(
        r"`RUSTC_WRAPPER: '([^']*)'` in the step's `env:`", documentation
    )
    root_command = re.search(r"`(sudo -E env RUSTC_WRAPPER= make test)`", documentation)
    assert step_value is not None, "README must document an empty step wrapper"
    assert root_command is not None, "README must document the root-lane opt-out"
    assert step_value.group(1) == "", "The step opt-out must remain empty"
    assert shlex.split(root_command.group(1)) == [
        "sudo",
        "-E",
        "env",
        "RUSTC_WRAPPER=",
        "make",
        "test",
    ], "The root-lane example must retain its documented command shape"
    return step_value.group(1), root_command.group(1)


class TestDecliningAnInheritedWrapper:
    """Check documented wrapper opt-outs against shell-observed values.

    The README supplies the empty step value and root-lane assignment. The
    test substitutes a harmless observer for the documented build command and
    checks Bash's environment scope without invoking sudo, Make or Cargo.
    """

    @pytest.mark.parametrize(
        ("scenario", "expected"),
        [
            ("inherited", "inherited"),
            ("step-empty", ""),
            ("sudo-env-empty", ""),
            ("command-and-restoration", "scoped|inherited"),
        ],
        ids=["inherited", "step-empty", "sudo-env-empty", "command-and-restoration"],
    )
    def test_environment_scope(self, scenario: str, expected: str) -> None:
        """Observe inherited and README-documented wrapper assignments.

        Parameters
        ----------
        scenario : str
            Inherited, documented opt-out or command-local scope to exercise.
        expected : str
            Value printed by the observer under that shell scope.
        """
        step_value, root_command = _documented_wrapper_opt_outs()
        if scenario == "step-empty":
            script = f"RUSTC_WRAPPER={shlex.quote(step_value)} observe"
        elif scenario == "sudo-env-empty":
            command_words = shlex.split(root_command)
            observer = ["bash", "-c", 'printf %s "$RUSTC_WRAPPER"']
            script = shlex.join([*command_words[2:-2], *observer])
        elif scenario == "command-and-restoration":
            script = 'RUSTC_WRAPPER=scoped observe; printf "|"; observe'
        else:
            script = "observe"

        # The observer never launches Cargo/rustc.
        completed = subprocess.run(  # noqa: S603,TID251
            [
                requires_bash(),
                "-c",
                'observe() { printf %s "$RUSTC_WRAPPER"; }; ' + script,
            ],
            env={**os.environ, "RUSTC_WRAPPER": "inherited"},
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        )
        assert completed.returncode == 0, completed.stderr
        assert completed.stdout == expected, (
            f"Bash wrapper scope should print {expected!r}, got {completed.stdout!r}"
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
