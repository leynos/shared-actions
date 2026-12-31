"""Tests for the target installation helpers in the rust-build-release action."""

from __future__ import annotations

import os
import subprocess
import typing as typ
from pathlib import Path

import pytest
from plumbum.commands.processes import ProcessExecutionError
from rust_build_release_test_helpers import assert_no_toolchain_override
from shared_actions_conftest import (
    CMD_MOX_UNSUPPORTED,
    _register_cross_version_stub,
    _register_docker_info_stub,
    _register_podman_info_stub,
    _register_rustup_toolchain_stub,
)

from cmd_utils import RunResult

if typ.TYPE_CHECKING:
    from types import ModuleType

    from shared_actions_conftest import CmdMox

    from .conftest import HarnessFactory


pytestmark = pytest.mark.usefixtures("setup_manifest")


def _assert_no_timeout_trace(output: str) -> None:
    """Ensure TimeoutExpired tracebacks do not leak into CLI output."""
    assert "TimeoutExpired" not in output, output


@CMD_MOX_UNSUPPORTED
def test_skips_target_install_when_cross_available(
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
) -> None:
    """Continues when target addition fails but cross is available."""
    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)
    captured: dict[str, object] = {}

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)
    cross_path = _register_cross_version_stub(cmd_mox)
    docker_path = _register_docker_info_stub(cmd_mox)

    def fake_which(name: str) -> str | None:
        """Map cross, docker and rustup to their stub paths."""
        mapping = {
            "cross": cross_path,
            "docker": docker_path,
            "rustup": rustup_path,
        }
        return mapping.get(name)

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)

    def fake_run(cmd: object) -> None:
        """Fail ``rustup target add`` and keep the latest other command and env.

        Each non-failing call overwrites the previous command and environment.
        """
        parts = list(cmd.formulate())
        env = getattr(cmd, "env", {})
        if Path(parts[0]).name == "rustup" and parts[1:3] == ["target", "add"]:
            raise ProcessExecutionError(parts, 1, "", "")
        captured["parts"] = parts
        captured["env"] = env

    app_env.patch_attr("run_cmd", fake_run)

    cmd_mox.replay()

    main_module.main("aarch64-pc-windows-gnu", default_toolchain)
    cmd_mox.verify()
    build_cmd = typ.cast("list[str]", captured["parts"])
    assert Path(build_cmd[0]).name == "cross"
    assert_no_toolchain_override(build_cmd)
    assert captured["env"] == {
        "RUSTUP_TOOLCHAIN": f"{default_toolchain}-x86_64-unknown-linux-gnu"
    }


@CMD_MOX_UNSUPPORTED
def test_errors_when_target_unsupported_without_cross(
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Emits an error when the toolchain lacks the requested target."""
    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)

    def fake_which(name: str) -> str | None:
        """Return the rustup stub path and None for every other name."""
        return rustup_path if name == "rustup" else None

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)

    def run_cmd_side_effect(cmd: list[str]) -> None:
        """Fail ``rustup target add`` calls with a process error."""
        if Path(cmd[0]).name == "rustup" and cmd[1:3] == ["target", "add"]:
            raise ProcessExecutionError(cmd, 1, "", "")

    app_env.patch_run_cmd(run_cmd_side_effect)
    app_env.patch_attr("ensure_cross", lambda *_: (None, None))
    app_env.patch_attr("runtime_available", lambda name: False)

    cmd_mox.replay()
    with pytest.raises(main_module.typer.Exit):
        main_module.main("thumbv7em-none-eabihf", default_toolchain)
    cmd_mox.verify()

    err = capsys.readouterr().err
    assert "does not support target 'thumbv7em-none-eabihf'" in err


@CMD_MOX_UNSUPPORTED
def _setup_container_test_environment(
    cross_module: ModuleType,
    main_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
    *,
    cross_available: bool,
    container_available: bool,
) -> tuple[str, str | None]:
    """Configure module harnesses and mocks for container prerequisite tests."""
    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)
    cross_path: str | None = None
    if cross_available:
        cross_path = _register_cross_version_stub(cmd_mox)

    def fake_which(name: str) -> str | None:
        """Return the rustup stub, plus the cross stub when it is registered."""
        mapping = {"rustup": rustup_path}
        if cross_path is not None:
            mapping["cross"] = cross_path
        return mapping.get(name)

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)
    app_env.patch_attr(
        "ensure_cross",
        lambda *_: (cross_path, "0.2.5") if cross_available else (None, None),
    )
    app_env.patch_attr(
        "runtime_available",
        lambda runtime: container_available if runtime == "docker" else False,
    )

    if not cross_available:
        shim_dir = cmd_mox.environment.shim_dir
        if shim_dir is not None:
            for name in ("cross", "cross.exe"):
                (shim_dir / name).unlink(missing_ok=True)

    return default_toolchain, cross_path


def _assert_error_phrases(err: str, expected_phrases: tuple[str, ...]) -> None:
    """Validate that container prerequisite errors include the right hints."""
    assert "requires cross" in err
    assert ("cross" in err) or ("container runtime" in err)
    for phrase in expected_phrases:
        assert phrase in err
    if len(expected_phrases) > 1:
        assert ", ".join(expected_phrases) in err
    for phrase in {
        "cross is not installed",
        "no container runtime detected",
    } - set(expected_phrases):
        assert phrase not in err


@CMD_MOX_UNSUPPORTED
@pytest.mark.parametrize(
    ("cross_available", "container_available", "expected_phrases"),
    [
        (False, False, ("cross is not installed", "no container runtime detected")),
        (False, True, ("cross is not installed",)),
        (True, False, ("no container runtime detected",)),
    ],
)
def test_container_required_target_reports_missing_prerequisites(
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
    capsys: pytest.CaptureFixture[str],
    *,
    cross_available: bool,
    container_available: bool,
    expected_phrases: tuple[str, ...],
) -> None:
    """Errors when prerequisites for containerized builds are missing."""
    default_toolchain, _ = _setup_container_test_environment(
        cross_module,
        main_module,
        module_harness,
        cmd_mox,
        cross_available=cross_available,
        container_available=container_available,
    )
    cmd_mox.replay()
    with pytest.raises(main_module.typer.Exit):
        main_module.main("x86_64-unknown-freebsd", default_toolchain)
    cmd_mox.verify()

    err = capsys.readouterr().err
    _assert_error_phrases(err, expected_phrases)


@CMD_MOX_UNSUPPORTED
def test_builds_freebsd_target_with_cross_and_container(
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Succeeds when cross and a container runtime are available."""
    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    cross_path = _register_cross_version_stub(cmd_mox)
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)
    docker_path = _register_docker_info_stub(cmd_mox)

    def fake_which(name: str) -> str | None:
        """Map rustup, cross and docker to their stub paths."""
        mapping = {
            "rustup": rustup_path,
            "cross": cross_path,
            "docker": docker_path,
        }
        return mapping.get(name)

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)
    app_env.patch_attr("ensure_cross", lambda *_: (cross_path, "0.2.5"))
    app_env.patch_attr("runtime_available", lambda runtime: runtime == "docker")

    commands: list[list[str]] = []

    def record_run(cmd: list[str]) -> None:
        """Append the command to the recorded list."""
        commands.append(cmd)

    app_env.patch_run_cmd(record_run)

    cmd_mox.replay()
    main_module.main("x86_64-unknown-freebsd", default_toolchain)
    cmd_mox.verify()

    assert commands, "expected commands to be executed"
    assert Path(commands[-1][0]).name == "cross"
    captured = capsys.readouterr()
    _assert_no_timeout_trace(captured.err)
    assert "::warning:: failed to set display override" not in captured.err


@CMD_MOX_UNSUPPORTED
def test_cross_no_docker_disallowed_for_container_required_target(
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rejects CROSS_NO_DOCKER when a container runtime is required."""
    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    cross_path = _register_cross_version_stub(cmd_mox)
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)

    def fake_which(name: str) -> str | None:
        """Map rustup and cross to their stub paths."""
        mapping = {
            "rustup": rustup_path,
            "cross": cross_path,
        }
        return mapping.get(name)

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)
    app_env.patch_attr("ensure_cross", lambda *_: (cross_path, "0.2.5"))
    app_env.patch_attr("runtime_available", lambda _: False)
    app_env.patch_platform("win32")
    app_env.monkeypatch.setenv("CROSS_NO_DOCKER", "1")

    cmd_mox.replay()
    with pytest.raises(main_module.typer.Exit):
        main_module.main("x86_64-unknown-freebsd", default_toolchain)
    cmd_mox.verify()

    err = capsys.readouterr().err
    assert "requires cross" in err
    assert "CROSS_NO_DOCKER=1 is unsupported" in err


@CMD_MOX_UNSUPPORTED
def test_errors_when_cross_container_start_fails(
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Fails with an error when cross cannot launch the container runtime."""
    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    cross_path = _register_cross_version_stub(cmd_mox)
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)
    docker_path = _register_docker_info_stub(cmd_mox)

    def fake_which(name: str) -> str | None:
        """Map rustup, cross and docker to their stub paths."""
        mapping = {
            "rustup": rustup_path,
            "cross": cross_path,
            "docker": docker_path,
        }
        return mapping.get(name)

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)
    app_env.patch_attr("ensure_cross", lambda *_: (cross_path, "0.2.5"))
    app_env.patch_attr("runtime_available", lambda runtime: runtime == "docker")

    def run_cmd_side_effect(cmd: list[str]) -> None:
        """Raise a process error with exit code 125 for cross calls."""
        if cmd and Path(cmd[0]).name == "cross":
            raise ProcessExecutionError(cmd, 125, "", "")

    app_env.patch_run_cmd(run_cmd_side_effect)

    cmd_mox.replay()
    with pytest.raises(main_module.typer.Exit) as exc_info:
        main_module.main("x86_64-unknown-freebsd", default_toolchain)
    cmd_mox.verify()

    assert exc_info.value.exit_code == 125
    err = capsys.readouterr().err
    assert "failed to start a container runtime" in err
    assert not any(call[0] == "cargo" for call in app_env.calls)


@CMD_MOX_UNSUPPORTED
def test_sets_cross_container_engine_when_docker_available(
    capsys: pytest.CaptureFixture[str],
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
) -> None:
    """Automatically export CROSS_CONTAINER_ENGINE when Docker is detected."""
    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    cross_path = _register_cross_version_stub(cmd_mox)
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)
    docker_path = _register_docker_info_stub(cmd_mox)

    def fake_which(name: str) -> str | None:
        """Map rustup, cross and docker to their stub paths."""
        mapping = {
            "rustup": rustup_path,
            "cross": cross_path,
            "docker": docker_path,
        }
        return mapping.get(name)

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)
    app_env.patch_attr("ensure_cross", lambda *_: (cross_path, "0.2.5"))
    app_env.patch_attr("runtime_available", lambda runtime: runtime == "docker")
    isolated_env = dict(os.environ)
    isolated_env.pop("CROSS_CONTAINER_ENGINE", None)
    app_env.monkeypatch.setattr(os, "environ", isolated_env)

    engines: list[str | None] = []

    def record_engine(cmd: list[str]) -> None:
        """Record the CROSS_CONTAINER_ENGINE value seen by each cross call."""
        if cmd and Path(cmd[0]).name == "cross":
            engines.append(os.environ.get("CROSS_CONTAINER_ENGINE"))

    app_env.patch_run_cmd(record_engine)

    cmd_mox.replay()
    main_module.main("x86_64-unknown-freebsd", default_toolchain)
    cmd_mox.verify()

    assert engines == ["docker"]
    assert "using docker" in capsys.readouterr().out


@CMD_MOX_UNSUPPORTED
def test_sets_cross_container_engine_when_only_podman_available(
    capsys: pytest.CaptureFixture[str],
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
) -> None:
    """Prefers Podman when Docker is unavailable."""
    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    cross_path = _register_cross_version_stub(cmd_mox)
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)
    podman_path = _register_podman_info_stub(cmd_mox)

    def fake_which(name: str) -> str | None:
        """Map rustup, cross and podman to their stub paths."""
        mapping = {
            "rustup": rustup_path,
            "cross": cross_path,
            "podman": podman_path,
        }
        return mapping.get(name)

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)
    app_env.patch_attr("ensure_cross", lambda *_: (cross_path, "0.2.5"))
    app_env.patch_attr("runtime_available", lambda runtime: runtime == "podman")
    isolated_env = dict(os.environ)
    isolated_env.pop("CROSS_CONTAINER_ENGINE", None)
    app_env.monkeypatch.setattr(os, "environ", isolated_env)

    engines: list[str | None] = []

    def record_engine(cmd: list[str]) -> None:
        """Record the CROSS_CONTAINER_ENGINE value seen by each cross call."""
        if cmd and cmd[0] == "cross":
            engines.append(os.environ.get("CROSS_CONTAINER_ENGINE"))

    app_env.patch_run_cmd(record_engine)

    cmd_mox.replay()
    main_module.main("x86_64-unknown-freebsd", default_toolchain)
    cmd_mox.verify()

    assert engines == ["podman"]
    assert "using podman" in capsys.readouterr().out
    assert os.environ.get("CROSS_CONTAINER_ENGINE") != "podman"


@CMD_MOX_UNSUPPORTED
def test_preserves_existing_cross_container_engine(
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
) -> None:
    """Does not override a pre-existing CROSS_CONTAINER_ENGINE value."""
    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    cross_path = _register_cross_version_stub(cmd_mox)
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)
    docker_path = _register_docker_info_stub(cmd_mox)

    def fake_which(name: str) -> str | None:
        """Map rustup, cross and docker to their stub paths."""
        mapping = {
            "rustup": rustup_path,
            "cross": cross_path,
            "docker": docker_path,
        }
        return mapping.get(name)

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)
    app_env.patch_attr("ensure_cross", lambda *_: (cross_path, "0.2.5"))
    app_env.patch_attr("runtime_available", lambda runtime: runtime == "docker")
    app_env.monkeypatch.setenv("CROSS_CONTAINER_ENGINE", "custom")

    engines: list[str | None] = []

    def record_engine(cmd: list[str]) -> None:
        """Record the CROSS_CONTAINER_ENGINE value seen by each cross call."""
        if cmd and cmd[0] == "cross":
            engines.append(os.environ.get("CROSS_CONTAINER_ENGINE"))

    app_env.patch_run_cmd(record_engine)

    cmd_mox.replay()
    main_module.main("x86_64-unknown-freebsd", default_toolchain)
    cmd_mox.verify()

    assert engines == ["custom"]


@CMD_MOX_UNSUPPORTED
@pytest.mark.parametrize(
    ("target", "host_target", "expected"),
    [
        ("x86_64-unknown-freebsd", "x86_64-unknown-linux-gnu", True),
        ("x86_64-unknown-openbsd", "x86_64-unknown-linux-gnu", True),
        ("x86_64-unknown-netbsd", "x86_64-unknown-linux-gnu", True),
        ("x86_64-unknown-openbsd", "x86_64-unknown-openbsd", False),
        ("x86_64-unknown-netbsd", "x86_64-unknown-netbsd", False),
    ],
)
def test_decide_cross_usage_marks_bsd_targets_for_container(
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
    target: str,
    host_target: str,
    *,
    expected: bool,
) -> None:
    """BSD targets require cross with containers unless host matches suffix."""
    _cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)

    app_env.patch_attr("ensure_cross", lambda *_: ("/fake/cross", "0.2.5"))
    app_env.patch_attr("_probe_runtime", lambda _name: False)

    cmd_mox.replay()

    decision = main_module._decide_cross_usage(
        toolchain_name="stable-x86_64-unknown-linux-gnu",
        target=target,
        host_target=host_target,
    )

    cmd_mox.verify()
    assert decision.requires_cross_container is expected


@CMD_MOX_UNSUPPORTED
def test_falls_back_to_cargo_when_cross_container_fails(
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
) -> None:
    """Falls back to cargo when cross exits with a container error."""
    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)

    def run_cmd_side_effect(cmd: list[str]) -> None:
        """Raise a process error with exit code 125 for cross calls."""
        if cmd and Path(cmd[0]).name == "cross":
            raise ProcessExecutionError(cmd, 125, "", "")

    app_env.patch_run_cmd(run_cmd_side_effect)

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)
    cross_path = _register_cross_version_stub(cmd_mox)

    def fake_which(name: str) -> str | None:
        """Return the rustup stub path and None for every other name."""
        return rustup_path if name == "rustup" else None

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)

    app_env.patch_attr("ensure_cross", lambda required: (cross_path, required))
    app_env.patch_attr("runtime_available", lambda name: True)

    cmd_mox.replay()
    main_module.main("x86_64-unknown-linux-gnu", default_toolchain)
    cmd_mox.verify()
    build_cmd = app_env.calls[-1]
    assert build_cmd[0] == "cargo"
    assert build_cmd[1] == f"+{default_toolchain}-x86_64-unknown-linux-gnu"


@CMD_MOX_UNSUPPORTED
def test_falls_back_to_cargo_when_podman_unusable(
    main_module: ModuleType,
    cross_module: ModuleType,
    runtime_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Fallback to cargo when podman runtime detection fails quickly (issue #97)."""
    cross_env = module_harness(cross_module)
    runtime_env = module_harness(runtime_module)
    app_env = module_harness(main_module)

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    cross_path = _register_cross_version_stub(cmd_mox)
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)
    podman_path = _register_podman_info_stub(cmd_mox, exit_code=1)

    def fake_which(name: str) -> str | None:
        """Map podman, cross and rustup to their stub paths; other names miss."""
        if name == "podman":
            return podman_path
        if name == "cross":
            return cross_path
        return rustup_path if name == "rustup" else None

    cross_env.patch_shutil_which(fake_which)
    runtime_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)

    app_env.patch_attr("ensure_cross", lambda required: (cross_path, required))
    app_env.patch_attr("runtime_available", runtime_module.runtime_available)

    cmd_mox.replay()
    main_module.main("x86_64-unknown-linux-gnu", default_toolchain)
    cmd_mox.verify()

    assert any(cmd[0] == "cargo" for cmd in app_env.calls)
    assert all(cmd[0] != "cross" for cmd in app_env.calls)
    captured = capsys.readouterr()
    assert (
        "cross (0.2.5) requires a container runtime; "
        "using cargo (docker=False, podman=False)" in captured.out
    )
    _assert_no_timeout_trace(captured.err)


@pytest.mark.parametrize(
    "target",
    [
        "x86_64-pc-windows-msvc",
        "aarch64-pc-windows-gnu",
    ],
    ids=("x86_64-pc-windows-msvc", "aarch64-pc-windows-gnu"),
)
def test_windows_host_skips_container_probe_for_windows_targets(
    main_module: ModuleType,
    module_harness: HarnessFactory,
    target: str,
) -> None:
    """Does not probe container runtimes for Windows targets on Windows hosts."""
    harness = module_harness(main_module)
    harness.patch_platform("win32")

    default_toolchain = main_module.DEFAULT_TOOLCHAIN

    def fake_run(
        executable: str,
        args: list[str],
        *,
        allowed_names: tuple[str, ...],
        capture_output: bool = False,
        check: bool = False,
        text: bool = False,
        **_: object,
    ) -> subprocess.CompletedProcess[str]:
        """Answer rustup queries for a Windows target, with empty output otherwise."""
        _ = allowed_names
        cmd = [executable, *args]
        if executable == "/usr/bin/rustup" and args[:2] == ["toolchain", "list"]:
            stdout = f"{default_toolchain}-{target}\n"
            return subprocess.CompletedProcess(cmd, 0, stdout=stdout)
        if executable == "/usr/bin/rustup" and args[:2] == ["which", "rustc"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="/fake/rustc")
        return subprocess.CompletedProcess(cmd, 0, stdout="")

    harness.patch_subprocess_run(fake_run)
    harness.patch_run_cmd(lambda _: None)

    def fake_which(name: str) -> str | None:
        """Return the rustup path for ``rustup`` and None for other names."""
        return "/usr/bin/rustup" if name == "rustup" else None

    harness.patch_shutil_which(fake_which)
    runtime_calls: list[str] = []

    def fake_runtime(name: str, *, cwd: object | None = None) -> bool:
        """Record the runtime name probed and report it as unavailable."""
        runtime_calls.append(name)
        _ = cwd
        return False

    harness.patch_attr("runtime_available", fake_runtime)
    harness.patch_attr("ensure_cross", lambda *_: (None, None))

    main_module.main(target, default_toolchain)

    assert not runtime_calls


def test_windows_host_probes_container_for_non_windows_targets(
    main_module: ModuleType,
    module_harness: HarnessFactory,
) -> None:
    """Still probes container runtimes for non-Windows targets."""
    harness = module_harness(main_module)
    harness.patch_platform("win32")

    default_toolchain = main_module.DEFAULT_TOOLCHAIN

    def fake_run(
        executable: str,
        args: list[str],
        *,
        allowed_names: tuple[str, ...],
        capture_output: bool = False,
        check: bool = False,
        text: bool = False,
        **_: object,
    ) -> subprocess.CompletedProcess[str]:
        """Return a Windows MSVC toolchain for ``toolchain list``.

        Return a fake ``rustc`` path for ``which rustc``, and empty output
        for other calls.
        """
        _ = allowed_names
        cmd = [executable, *args]
        if executable == "/usr/bin/rustup" and args[:2] == ["toolchain", "list"]:
            stdout = f"{default_toolchain}-x86_64-pc-windows-msvc\n"
            return subprocess.CompletedProcess(cmd, 0, stdout=stdout)
        if executable == "/usr/bin/rustup" and args[:2] == ["which", "rustc"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="/fake/rustc")
        return subprocess.CompletedProcess(cmd, 0, stdout="")

    harness.patch_subprocess_run(fake_run)
    harness.patch_run_cmd(lambda _: None)

    def fake_which(name: str) -> str | None:
        """Return the rustup path for ``rustup`` and None for other names."""
        return "/usr/bin/rustup" if name == "rustup" else None

    harness.patch_shutil_which(fake_which)
    runtime_calls: list[str] = []

    def fake_runtime(name: str, *, cwd: object | None = None) -> bool:
        """Record the runtime name probed and report it as unavailable."""
        runtime_calls.append(name)
        _ = cwd
        return False

    harness.patch_attr("runtime_available", fake_runtime)
    harness.patch_attr("ensure_cross", lambda *_: (None, None))

    main_module.main("x86_64-unknown-linux-gnu", default_toolchain)

    assert set(runtime_calls) == {"docker", "podman"}


@pytest.mark.parametrize(
    ("host_platform", "target", "host_target", "should_probe"),
    [
        ("win32", "x86_64-pc-windows-msvc", "x86_64-unknown-linux-gnu", False),
        ("win32", "aarch64-pc-windows-gnu", "x86_64-unknown-linux-gnu", False),
        ("win32", "x86_64-uwp-windows-msvc", "x86_64-unknown-linux-gnu", False),
        ("win32", "x86_64-pc-windows-gnullvm", "x86_64-unknown-linux-gnu", False),
        ("win32", "x86_64-unknown-linux-gnu", "x86_64-pc-windows-msvc", True),
        ("linux", "x86_64-pc-windows-msvc", "x86_64-unknown-linux-gnu", True),
        # Native target: no container probe needed.
        ("linux", "x86_64-unknown-linux-gnu", "x86_64-unknown-linux-gnu", False),
        # Cross target on Linux: must probe for a container runtime.
        ("linux", "aarch64-unknown-linux-gnu", "x86_64-unknown-linux-gnu", True),
    ],
)
def test_should_probe_container_handles_windows_targets(
    main_module: ModuleType,
    host_platform: str,
    target: str,
    host_target: str,
    should_probe: bool,  # noqa: FBT001
) -> None:
    """Helper correctly decides when to probe container runtimes."""
    assert (
        main_module.should_probe_container(host_platform, target, host_target)
        is should_probe
    )


def test_probe_runtime_returns_runtime_available(
    main_module: ModuleType,
    module_harness: HarnessFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """_probe_runtime returns the underlying runtime availability flag."""
    harness = module_harness(main_module)
    harness.patch_attr("runtime_available", lambda name: name == "docker")

    assert main_module._probe_runtime("docker") is True
    assert main_module._probe_runtime("podman") is False

    captured = capsys.readouterr()
    assert captured.err == ""


def test_probe_runtime_warns_on_timeout(
    main_module: ModuleType,
    module_harness: HarnessFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Timeouts are converted into warnings and treated as unavailable."""
    harness = module_harness(main_module)

    def raise_timeout(name: str) -> bool:
        """Simulate a probe that exceeds its five second timeout."""
        raise subprocess.TimeoutExpired(cmd=f"{name} info", timeout=5)

    harness.patch_attr("runtime_available", raise_timeout)

    assert main_module._probe_runtime("podman") is False

    err = capsys.readouterr().err
    expected = (
        "::warning::podman runtime probe timed out after 5s; "
        "treating runtime as unavailable"
    )
    assert expected in err


def test_probe_runtime_warns_on_timeout_without_duration(
    main_module: ModuleType,
    module_harness: HarnessFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Timeout warnings omit duration when the exception lacks a timeout."""
    harness = module_harness(main_module)

    def raise_timeout(name: str) -> bool:
        """Simulate a probe that times out without a recorded duration."""
        _ = name
        raise subprocess.TimeoutExpired(cmd="docker info", timeout=None)

    harness.patch_attr("runtime_available", raise_timeout)

    assert main_module._probe_runtime("docker") is False

    err = capsys.readouterr().err
    expected = (
        "::warning::docker runtime probe timed out; treating runtime as unavailable"
    )
    assert expected in err


def test_probe_runtime_propagates_unexpected_error(
    main_module: ModuleType,
    module_harness: HarnessFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Errors other than timeouts propagate to the caller."""
    harness = module_harness(main_module)

    class ProbeError(RuntimeError):
        """Sentinel error for runtime probe tests."""

    def raise_error(name: str) -> bool:
        """Raise the sentinel ``ProbeError`` from the probe."""
        raise ProbeError

    harness.patch_attr("runtime_available", raise_error)

    with pytest.raises(ProbeError):
        main_module._probe_runtime("docker")

    captured = capsys.readouterr()
    assert captured.err == ""


def test_runtime_available_handles_timeout(
    main_module: ModuleType,
    module_harness: HarnessFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Treat runtime probe timeouts as unavailable while still completing the build."""
    harness = module_harness(main_module)
    default_toolchain = main_module.DEFAULT_TOOLCHAIN

    harness.patch_shutil_which(
        lambda name: "/usr/bin/rustup" if name == "rustup" else None
    )

    def fake_run_validated(
        executable: str, args: list[str], **_: object
    ) -> subprocess.CompletedProcess[str]:
        """Answer the rustup toolchain list and fail on any other call."""
        if executable == "/usr/bin/rustup" and args[:2] == ["toolchain", "list"]:
            stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
            return subprocess.CompletedProcess([executable, *args], 0, stdout=stdout)
        pytest.fail(f"unexpected run_validated call: {executable} {args}")

    harness.patch_attr("run_validated", fake_run_validated)

    commands: list[list[str]] = []

    def record_run_cmd(cmd: list[str]) -> None:
        """Record each command and fail on anything but rustup target add or cargo."""
        commands.append(cmd)
        if cmd[:3] == ["rustup", "target", "add"]:
            return
        if cmd and cmd[0] == "cargo":
            return
        pytest.fail(f"unexpected run_cmd call: {cmd}")

    harness.patch_run_cmd(record_run_cmd)
    harness.patch_attr("configure_windows_linkers", lambda *_: None)

    def timeout_runtime(_name: str, *, cwd: object | None = None) -> bool:
        """Simulate a runtime probe that times out after ten seconds."""
        _ = cwd
        raise subprocess.TimeoutExpired(cmd="podman info", timeout=10)

    harness.patch_attr("runtime_available", timeout_runtime)
    harness.patch_attr("ensure_cross", lambda *_: (None, None))

    main_module.main("thumbv7em-none-eabihf", default_toolchain)

    out, err = capsys.readouterr()
    expected_docker = (
        "::warning::docker runtime probe timed out after 10s; "
        "treating runtime as unavailable"
    )
    expected_podman = (
        "::warning::podman runtime probe timed out after 10s; "
        "treating runtime as unavailable"
    )
    assert expected_docker in err
    assert expected_podman in err
    assert "cross missing; using cargo" in out
    _assert_no_timeout_trace(err)

    assert len(commands) >= 2
    assert commands[0][:3] == ["rustup", "target", "add"]
    assert commands[1][0] == "cargo"
    assert commands[1][1].startswith("+")
    assert commands[1][-1] == "thumbv7em-none-eabihf"


def test_configure_windows_linkers_prefers_toolchain_gcc(
    toolchain_module: ModuleType,
    module_harness: HarnessFactory,
    tmp_path: Path,
) -> None:
    """Toolchain-provided GCC is preferred for Windows host builds."""
    harness = module_harness(toolchain_module)
    harness.patch_platform("win32")
    toolchain_name = "1.89.0-x86_64-pc-windows-gnu"
    host_triple = "x86_64-pc-windows-gnu"
    rustup_path = "/usr/bin/rustup"

    toolchain_root = tmp_path / "toolchain"
    rustc_path = toolchain_root / "bin" / "rustc.exe"
    rustc_path.parent.mkdir(parents=True)
    rustc_path.write_text("", encoding="utf-8")
    host_linker = toolchain_root / "lib" / "rustlib" / host_triple / "bin" / "gcc.exe"
    host_linker.parent.mkdir(parents=True)
    host_linker.write_text("", encoding="utf-8")

    def fake_run(
        executable: str,
        args: list[str],
        *,
        allowed_names: tuple[str, ...],
        method: str = "run",
        **run_kwargs: object,
    ) -> RunResult:
        """Check the rustup ``which`` call and return the toolchain rustc path."""
        _ = allowed_names
        cmd = [executable, *args]
        assert Path(cmd[0]) == Path(rustup_path)
        assert cmd[1] == "which"
        assert method == "run"
        assert not run_kwargs
        return RunResult(0, str(rustc_path), "")

    harness.monkeypatch.setattr(toolchain_module, "run_validated", fake_run)
    harness.monkeypatch.setattr(toolchain_module.shutil, "which", lambda name: None)
    harness.monkeypatch.delenv(
        "CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER", raising=False
    )

    toolchain_module.configure_windows_linkers(toolchain_name, host_triple, rustup_path)

    expected = str(host_linker)
    assert os.environ["CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER"] == expected


@pytest.mark.parametrize(
    "linker_name",
    [
        "aarch64-w64-mingw32-gcc",
        "aarch64-w64-mingw32-clang",
    ],
)
def test_configure_windows_linkers_sets_cross_linker(
    toolchain_module: ModuleType,
    module_harness: HarnessFactory,
    tmp_path: Path,
    linker_name: str,
) -> None:
    """Cross linkers discovered on PATH are exported for non-host targets."""
    harness = module_harness(toolchain_module)
    harness.patch_platform("win32")
    toolchain_name = "1.89.0-x86_64-pc-windows-gnu"
    rustup_path = "/usr/bin/rustup"
    host_triple = "x86_64-pc-windows-gnu"
    target_triple = "aarch64-pc-windows-gnu"

    toolchain_root = tmp_path / "toolchain"
    rustc_path = toolchain_root / "bin" / "rustc.exe"
    rustc_path.parent.mkdir(parents=True)
    rustc_path.write_text("", encoding="utf-8")
    host_linker = toolchain_root / "lib" / "rustlib" / host_triple / "bin" / "gcc.exe"
    host_linker.parent.mkdir(parents=True)
    host_linker.write_text("", encoding="utf-8")
    cross_linker = tmp_path / f"{linker_name}.exe"
    cross_linker.write_text("", encoding="utf-8")

    def fake_run(
        executable: str,
        args: list[str],
        *,
        allowed_names: tuple[str, ...],
        method: str = "run",
        **run_kwargs: object,
    ) -> RunResult:
        """Check the rustup ``which`` call and return the toolchain rustc path."""
        _ = allowed_names
        cmd = [executable, *args]
        assert Path(cmd[0]) == Path(rustup_path)
        assert cmd[1] == "which"
        assert method == "run"
        assert not run_kwargs
        return RunResult(0, str(rustc_path), "")

    harness.monkeypatch.setattr(toolchain_module, "run_validated", fake_run)

    def fake_which(name: str) -> str | None:
        """Return the cross linker path only for the linker name under test."""
        return str(cross_linker) if name == linker_name else None

    harness.monkeypatch.setattr(toolchain_module.shutil, "which", fake_which)
    harness.monkeypatch.delenv(
        "CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER", raising=False
    )
    harness.monkeypatch.delenv(
        "CARGO_TARGET_AARCH64_PC_WINDOWS_GNU_LINKER", raising=False
    )

    toolchain_module.configure_windows_linkers(
        toolchain_name, target_triple, rustup_path
    )

    host_env = os.environ["CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER"]
    cross_env = os.environ["CARGO_TARGET_AARCH64_PC_WINDOWS_GNU_LINKER"]
    assert host_env == str(host_linker)
    assert cross_env == str(cross_linker)


def test_configure_windows_linkers_raises_on_rustup_failure(
    toolchain_module: ModuleType,
    module_harness: HarnessFactory,
) -> None:
    """Rustup discovery failures propagate as CalledProcessError."""
    harness = module_harness(toolchain_module)
    harness.patch_platform("win32")
    toolchain_name = "1.89.0-x86_64-pc-windows-gnu"
    host_triple = "x86_64-pc-windows-gnu"
    rustup_path = "/usr/bin/rustup"

    def fake_run(
        executable: str,
        args: list[str],
        *,
        allowed_names: tuple[str, ...],
        method: str = "run",
        **run_kwargs: object,
    ) -> RunResult:
        """Return a failing rustup ``which`` result with exit code 9."""
        _ = allowed_names
        assert method == "run"
        assert not run_kwargs
        assert Path(executable) == Path(rustup_path)
        assert args
        assert args[0] == "which"
        return RunResult(9, "", "rustup error")

    harness.monkeypatch.setattr(toolchain_module, "run_validated", fake_run)
    harness.monkeypatch.setattr(toolchain_module.shutil, "which", lambda name: None)
    harness.monkeypatch.delenv(
        "CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER", raising=False
    )

    with pytest.raises(subprocess.CalledProcessError) as excinfo:
        toolchain_module.configure_windows_linkers(
            toolchain_name, host_triple, rustup_path
        )

    exc = excinfo.value
    assert exc.returncode == 9
    assert Path(exc.cmd[0]) == Path(rustup_path)
    assert exc.cmd[1] == "which"
    assert exc.stderr == "rustup error"
    assert "CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER" not in os.environ


def test_configure_windows_linkers_ignores_missing_rustup(
    toolchain_module: ModuleType,
    module_harness: HarnessFactory,
) -> None:
    """Missing rustup executables do not raise during linker configuration."""
    harness = module_harness(toolchain_module)
    harness.patch_platform("win32")
    toolchain_name = "1.89.0-x86_64-pc-windows-gnu"
    host_triple = "x86_64-pc-windows-gnu"
    rustup_path = "/usr/bin/rustup"

    def fake_run(
        executable: str,
        args: list[str],
        *,
        allowed_names: tuple[str, ...],
        method: str = "run",
        **run_kwargs: object,
    ) -> RunResult:
        """Raise ``FileNotFoundError`` to simulate a missing rustup binary."""
        _ = allowed_names
        assert method == "run"
        assert not run_kwargs
        assert Path(executable) == Path(rustup_path)
        assert args[0] == "which"
        message = "rustup not found"
        raise FileNotFoundError(message)

    harness.monkeypatch.setattr(toolchain_module, "run_validated", fake_run)
    harness.monkeypatch.setattr(toolchain_module.shutil, "which", lambda _: None)
    harness.monkeypatch.delenv(
        "CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER", raising=False
    )

    toolchain_module.configure_windows_linkers(toolchain_name, host_triple, rustup_path)

    assert "CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER" not in os.environ


@pytest.fixture
def ensure_packaging_version() -> None:
    """Ensure packaging.version is importable for dependency guards."""
    import packaging.version  # noqa: F401


def test_main_propagates_windows_linker_rustup_failure(
    ensure_packaging_version: None,
    main_module: ModuleType,
    toolchain_module: ModuleType,
    module_harness: HarnessFactory,
) -> None:
    """Behavioural coverage for rustup discovery failures in the action entrypoint."""
    harness = module_harness(main_module)
    harness.patch_platform("win32")
    toolchain_name = "1.89.0-x86_64-pc-windows-gnu"
    rustup_path = "/usr/bin/rustup"
    target = "x86_64-pc-windows-gnu"

    def fake_run(
        executable: str,
        args: list[str],
        *,
        allowed_names: tuple[str, ...],
        method: str = "run",
        **run_kwargs: object,
    ) -> RunResult:
        """Return a failing rustup ``which`` result with exit code 9."""
        _ = allowed_names
        assert method == "run"
        assert not run_kwargs
        assert Path(executable) == Path(rustup_path)
        assert args[0] == "which"
        return RunResult(9, "", "rustup error")

    harness.monkeypatch.setattr(toolchain_module, "run_validated", fake_run)
    harness.patch_attr(
        "configure_windows_linkers", toolchain_module.configure_windows_linkers
    )
    harness.patch_attr("_resolve_target_argument", lambda value: value)
    harness.patch_attr("_ensure_rustup_exec", lambda: rustup_path)
    harness.patch_attr(
        "_resolve_toolchain",
        lambda *_: toolchain_name,
    )
    harness.patch_attr("_ensure_target_installed", lambda *_: True)
    harness.patch_attr(
        "_decide_cross_usage",
        lambda *_args, **_kwargs: main_module._CrossDecision(
            cross_path=None,
            cross_version=None,
            use_cross=False,
            cargo_toolchain_spec=None,
            use_cross_local_backend=False,
            docker_present=False,
            podman_present=False,
            has_container=False,
            container_engine=None,
            requires_cross_container=False,
        ),
    )
    harness.monkeypatch.delenv(
        "CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER", raising=False
    )

    with pytest.raises(subprocess.CalledProcessError) as excinfo:
        main_module.main(target, toolchain_name)

    exc = excinfo.value
    assert exc.returncode == 9
    assert Path(exc.cmd[0]) == Path(rustup_path)
    assert exc.cmd[1] == "which"
    assert exc.stderr == "rustup error"
    assert "CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER" not in os.environ
