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


class TestDecliningAnInheritedWrapper:
    """Prove documented wrapper opt-outs with shell-observed values.

    The command-scoped assignments, empty environment value and restoration
    case are exercised as Bash processes; no README text is used as a proxy
    for runtime behaviour.
    """

    @pytest.mark.parametrize(
        ("script", "expected"),
        [
            ("observe", "inherited"),
            ("RUSTC_WRAPPER='' observe", ""),
            ("env RUSTC_WRAPPER= bash -c 'printf %s \"$RUSTC_WRAPPER\"'", ""),
            ('RUSTC_WRAPPER=scoped observe; printf "|"; observe', "scoped|inherited"),
        ],
        ids=["inherited", "step-empty", "sudo-env-empty", "command-and-restoration"],
    )
    def test_environment_scope(self, script: str, expected: str) -> None:
        """Bash exposes the documented value and restores command assignments.

        Parameters
        ----------
        script : str
            Shell invocation equivalent to one documented step-scoped form.
        expected : str
            Value printed by the observer under the scoped environment.
        """
        completed = subprocess.run(  # noqa: S603,TID251 - Bash observer never launches Cargo/rustc.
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
