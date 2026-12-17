"""Fixtures and subprocess observations for rustc-wrapper scoping tests."""

from __future__ import annotations

import contextlib
import dataclasses as dc
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import textwrap
import typing as typ
from pathlib import Path

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from plumbum import local

from test_support.packaging_targets import _effective_target_root, _validate_target_root

if typ.TYPE_CHECKING:
    import collections.abc as cabc

REPOSITORY = Path(__file__).resolve().parents[4]
PROPERTY_CASES = settings(max_examples=40, derandomize=True, database=None)
PATH_PARTS = st.lists(
    st.from_regex(r"node-[a-z0-9]{1,8}", fullmatch=True), min_size=1, max_size=3
)
ENVIRONMENT = st.dictionaries(
    st.one_of(
        st.sampled_from(
            [
                "RUSTC_WRAPPER",
                "RUSTDOC",
                "CARGO_HOME",
                "CARGO_TARGET_DIR",
                "CARGO_BUILD_TARGET",
                "RUSTC_WORKSPACE_WRAPPER",
                "INHERITED_WORKSPACE_WRAPPER",
            ]
        ),
        st.from_regex(r"[A-Z][A-Z0-9_]{0,12}", fullmatch=True),
    ),
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 /:._-", max_size=32),
    max_size=12,
)
pytestmark = pytest.mark.skipif(
    shutil.which("cargo") is None or shutil.which("bash") is None,
    reason="needs cargo and bash",
)
OBSERVED_CARGO_ENVIRONMENT = (
    "RUSTC_WRAPPER",
    "RUSTDOC",
    "CARGO_HOME",
    "CARGO_TARGET_DIR",
    "CARGO_BUILD_TARGET",
)


def _host_target() -> str:
    """Return the host target reported by Cargo without invoking a compiler."""
    cargo = shutil.which("cargo")
    if cargo is None:
        pytest.skip("needs cargo")
    version = local[cargo]("-vV", timeout=10)
    host = next(
        (
            line.removeprefix("host: ")
            for line in version.splitlines()
            if line.startswith("host: ")
        ),
        None,
    )
    if host is None:
        message = "cargo -vV did not report its host target"
        raise RuntimeError(message)
    return host


@dc.dataclass(frozen=True)
class _CargoBuildObservation:
    """Capture real compiler-wrapper calls and Cargo's reported executable."""

    wrapper_calls: tuple[tuple[str, ...], ...]
    compiler_environments: tuple[dict[str, str | None], ...]
    target_root: Path
    executable: Path
    executable_was_file: bool
    host_target: str
    cargo_build_target: str | None


@pytest.fixture
def project() -> cabc.Iterator[Path]:
    """Yield an owned local crate and Bash wrapper observers.

    Yields
    ------
    pathlib.Path
        The minimal crate directory. Its parent owns all temporary sources,
        observer scripts, and fallback Cargo targets until each child exits.

    Notes
    -----
    The setup-rust conftest skips this whole test directory on Windows because
    cmd-mox IPC is unavailable there. Shell invocations use Bash explicitly,
    but collection remains subject to that existing suite-level skip.
    """
    if shutil.which("cargo") is None or shutil.which("bash") is None:
        pytest.skip("needs cargo and bash")
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    parent = REPOSITORY / "target" / "pytest-integration" / worker
    _resolve_target_root(REPOSITORY, str(parent), parent)
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="wrapper-source-", dir=parent) as owned:
        crate = Path(owned) / "crate"
        (crate / "src").mkdir(parents=True)
        (crate / "Cargo.toml").write_text(
            '[package]\nname = "probe"\nversion = "0.0.0"\nedition = "2021"\n',
            encoding="utf-8",
        )
        (crate / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
        wrapper = Path(owned) / "wrapper.sh"
        wrapper.write_text(
            textwrap.dedent(
                """\
                #!/usr/bin/env bash
                printf '%s\\0' "$#" "$@" >> "$WRAPPER_LOG"
                if [[ -n "${WRAPPER_ENV_LOG:-}" ]]; then
                for name in \
                    RUSTC_WRAPPER RUSTDOC CARGO_HOME \
                    CARGO_TARGET_DIR CARGO_BUILD_TARGET; do
                        case "$name" in
                            RUSTC_WRAPPER)
                                present=${RUSTC_WRAPPER+x}; value=${RUSTC_WRAPPER-} ;;
                            RUSTDOC)
                                present=${RUSTDOC+x}; value=${RUSTDOC-} ;;
                            CARGO_HOME)
                                present=${CARGO_HOME+x}
                                value=${CARGO_HOME-} ;;
                            CARGO_TARGET_DIR)
                                present=${CARGO_TARGET_DIR+x}
                                value=${CARGO_TARGET_DIR-} ;;
                            CARGO_BUILD_TARGET)
                                present=${CARGO_BUILD_TARGET+x}
                                value=${CARGO_BUILD_TARGET-} ;;
                        esac
                        printf '%s\\0%s\\0%s\\0' "$name" "$present" "$value" \\
                            >> "$WRAPPER_ENV_LOG"
                    done
                fi
                if [[ -n "$INHERITED_WORKSPACE_WRAPPER" ]]; then
                    exec "$INHERITED_WORKSPACE_WRAPPER" "$@"
                fi
                exec "$@"
                """
            ),
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        yield crate


def _resolve_target_root(project: Path, inherited: str | None, fallback: Path) -> Path:
    """Use shared target mapping and validation for the local fixture scope."""
    root = _effective_target_root(project, inherited) if inherited else fallback
    _validate_target_root(root)
    return root


def _workspace_environment(inherited: dict[str, str], spy: Path) -> dict[str, str]:
    """Return a child environment that changes only workspace instrumentation."""
    return {
        **inherited,
        "INHERITED_WORKSPACE_WRAPPER": inherited.get("RUSTC_WORKSPACE_WRAPPER", ""),
        "RUSTC_WORKSPACE_WRAPPER": str(spy),
    }


def _relative_path_from(base: Path, target: Path) -> Path:
    """Return *target* relative to *base*, including parent traversal."""
    return target.relative_to(base, walk_up=True)


@contextlib.contextmanager
def _build_target_scope(project: Path, inherited: str | None) -> cabc.Iterator[Path]:
    """Borrow an inherited target or own and remove a test-local fallback."""
    with contextlib.ExitStack() as resources:
        if inherited:
            fallback = project / "target"
        else:
            _resolve_target_root(project, None, project.parent)
            fallback = Path(
                resources.enter_context(
                    tempfile.TemporaryDirectory(prefix="wrapper-", dir=project.parent)
                )
            )
        yield _resolve_target_root(project, inherited, fallback)


def _simulate_failed_borrowed_build(actual: Path, expected: Path) -> None:
    """Verify borrowed target identity before a simulated build failure."""
    assert actual.resolve() == expected.resolve(), (
        "a borrowed target must keep resolving to its owner's directory"
    )
    message = "simulated build failure"
    raise RuntimeError(message)


def _simulate_partial_build_failure(owned: Path) -> None:
    """Leave one owned output before a simulated child build failure."""
    (owned / "partial-output").write_text("partial", encoding="utf-8")
    message = "simulated build failure"
    raise RuntimeError(message)


def _build(
    project: Path,
    *,
    scoped: bool,
    inherited: dict[str, str] | None = None,
) -> _CargoBuildObservation:
    """Build the probe through inherited admission and report Cargo's artefact."""
    log = project.parent / "wrapper.log"
    environment_log = project.parent / "wrapper-environment.log"
    log.write_bytes(b"")
    environment_log.write_bytes(b"")
    wrapper = project.parent / "wrapper.sh"
    inherited_environment = dict(os.environ) if inherited is None else inherited.copy()
    host_target = _host_target()
    selected_target = inherited_environment.get("CARGO_BUILD_TARGET")
    with _build_target_scope(
        project, inherited_environment.get("CARGO_TARGET_DIR")
    ) as target_root:
        environment = {
            **_workspace_environment(inherited_environment, wrapper),
            "WRAPPER_LOG": str(log),
            "WRAPPER_ENV_LOG": str(environment_log),
            "CARGO_TARGET_DIR": str(target_root),
        }
        script = "cargo build -q --offline --message-format=json"
        if scoped:
            if "RUSTC_WORKSPACE_WRAPPER" in inherited_environment:
                environment["RUSTC_WORKSPACE_WRAPPER"] = inherited_environment[
                    "RUSTC_WORKSPACE_WRAPPER"
                ]
            else:
                environment.pop("RUSTC_WORKSPACE_WRAPPER", None)
            script = f"RUSTC_WORKSPACE_WRAPPER={shlex.quote(str(wrapper))} {script}"
        completed = subprocess.run(  # noqa: S603,TID251 - exercise Cargo through inherited admission.
            ["bash", "-c", script],  # noqa: S607
            capture_output=True,
            check=False,
            cwd=project,
            env=environment,
            text=True,
            # Shared Cargo locks and compile admission may outlast a fixed deadline.
            timeout=None,
        )
        assert completed.returncode == 0, completed.stderr
        executable = _reported_executable(completed.stdout, project)
        observed_environments = _read_wrapper_environments(environment_log)
        executable_was_file = executable.is_file()
        return _CargoBuildObservation(
            wrapper_calls=tuple(_read_wrapper_calls(log)),
            compiler_environments=tuple(observed_environments),
            target_root=target_root,
            executable=executable,
            executable_was_file=executable_was_file,
            host_target=host_target,
            cargo_build_target=selected_target,
        )


def _reported_executable(output: str, project: Path) -> Path:
    """Return the probe executable from Cargo's compiler-artifact JSON line."""
    paths: list[Path] = []
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        target = event.get("target", {})
        executable = event.get("executable")
        if event.get("reason") != "compiler-artifact":
            continue
        if target.get("name") != "probe" or not executable:
            continue
        artifact = Path(executable)
        paths.append(artifact if artifact.is_absolute() else project / artifact)
    assert len(paths) == 1, f"Cargo must report one probe executable, found {paths}"
    return paths[0]


def _read_wrapper_calls(log: Path) -> list[tuple[str, ...]]:
    """Decode argc-prefixed NUL records emitted by the actual shell wrapper."""
    tokens = log.read_bytes().split(b"\0")
    if tokens and not tokens[-1]:
        tokens.pop()
    calls: list[tuple[str, ...]] = []
    cursor = 0
    while cursor < len(tokens):
        argc = int(tokens[cursor])
        cursor += 1
        args = tokens[cursor : cursor + argc]
        if len(args) != argc:
            message = f"wrapper log ended inside an {argc}-argument call"
            raise AssertionError(message)
        calls.append(tuple(arg.decode() for arg in args))
        cursor += argc
    return calls


def _read_wrapper_environments(log: Path) -> list[dict[str, str | None]]:
    """Decode observed wrapper environment values, preserving unset vs empty."""
    tokens = log.read_bytes().split(b"\0")
    if tokens and not tokens[-1]:
        tokens.pop()
    observations: list[dict[str, str | None]] = []
    width = len(OBSERVED_CARGO_ENVIRONMENT) * 3
    if len(tokens) % width:
        message = "wrapper environment log ended inside an observation"
        raise AssertionError(message)
    for offset in range(0, len(tokens), width):
        values: dict[str, str | None] = {}
        record = tokens[offset : offset + width]
        for index in range(0, width, 3):
            name, present, value = record[index : index + 3]
            values[name.decode()] = value.decode() if present else None
        observations.append(values)
    return observations
