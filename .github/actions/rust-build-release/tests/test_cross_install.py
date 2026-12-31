"""Tests for cross installation and upgrade logic."""

from __future__ import annotations

import hashlib
import io
import subprocess
import tarfile
import typing as typ
import urllib.error
from email.message import Message

import pytest
from shared_actions_conftest import (
    CMD_MOX_UNSUPPORTED,
    _register_cross_version_stub,
    _register_rustup_toolchain_stub,
)

if typ.TYPE_CHECKING:
    from pathlib import Path
    from types import ModuleType

    from shared_actions_conftest import CmdMox

    from .conftest import CrossInstallContext, HarnessFactory


@CMD_MOX_UNSUPPORTED
def test_installs_cross_when_missing(
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
) -> None:
    """Installs cross when it is missing."""
    harness = module_harness(cross_module)
    cross_path = _register_cross_version_stub(cmd_mox)
    cross_checks = [None, cross_path]

    def fake_which(name: str) -> str | None:
        """Report ``cross`` as missing once, then present; other names are absent."""
        if name == "cross":
            return cross_checks.pop(0) if cross_checks else cross_path
        return None

    harness.patch_shutil_which(fake_which)

    cmd_mox.replay()
    path, ver = cross_module.ensure_cross("0.2.5")
    cmd_mox.verify()

    assert path == cross_path
    assert ver == "0.2.5"
    install = next(
        cmd for cmd in harness.calls if cmd[:3] == ["cargo", "install", "cross"]
    )
    assert "--locked" in install
    idx = install.index("--version")
    assert install[idx + 1] == "0.2.5"
    # Prove we did not take the git fallback path
    assert "--git" not in install
    assert "--tag" not in install


def test_cross_install_failure_non_windows(
    cross_module: ModuleType, module_harness: HarnessFactory
) -> None:
    """Raises an error if cross installation fails on non-Windows hosts."""
    harness = module_harness(cross_module)
    harness.patch_platform("linux")

    def fake_which(name: str) -> str | None:
        """Report ``cross`` as missing and resolve every other name to rustup."""
        return None if name == "cross" else "/usr/bin/rustup"

    def fail_install(cmd: list[str]) -> None:
        """Raise a ``ProcessExecutionError`` simulating a failed install."""
        raise cross_module.ProcessExecutionError(cmd, 1, "", "install failed")

    harness.patch_shutil_which(fake_which)
    harness.patch_run_cmd(fail_install)

    with pytest.raises(cross_module.ProcessExecutionError) as exc_info:
        cross_module.ensure_cross("0.2.5")

    assert exc_info.value.retcode == 1
    assert exc_info.value.stderr == "install failed"


@CMD_MOX_UNSUPPORTED
def test_upgrades_outdated_cross(
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
) -> None:
    """Upgrades cross when an older version is installed."""
    harness = module_harness(cross_module)

    cross_path = _register_cross_version_stub(
        cmd_mox, ["cross 0.2.4\n", "cross 0.2.5\n"]
    )

    def fake_which(name: str) -> str | None:
        """Return the stub path for ``cross`` and None for other names."""
        return cross_path if name == "cross" else None

    harness.patch_shutil_which(fake_which)

    cmd_mox.replay()
    path, ver = cross_module.ensure_cross("0.2.5")
    cmd_mox.verify()

    assert path == cross_path
    assert ver == "0.2.5"
    install = next(
        cmd for cmd in harness.calls if cmd[:3] == ["cargo", "install", "cross"]
    )
    assert "--locked" in install
    idx = install.index("--version")
    assert install[idx + 1] == "0.2.5"
    # Ensure upgrade used crates.io, not the git fallback
    assert "--git" not in install
    assert "--tag" not in install


@CMD_MOX_UNSUPPORTED
def test_uses_cached_cross(
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
) -> None:
    """Uses cached cross when version is sufficient."""
    harness = module_harness(cross_module)
    cross_path = _register_cross_version_stub(cmd_mox)

    def fake_which(name: str) -> str | None:
        """Return the stub path for ``cross`` and None for other names."""
        return cross_path if name == "cross" else None

    harness.patch_shutil_which(fake_which)

    cmd_mox.replay()
    path, ver = cross_module.ensure_cross("0.2.5")
    cmd_mox.verify()

    assert path == cross_path
    assert ver == "0.2.5"
    assert not harness.calls


@CMD_MOX_UNSUPPORTED
def test_installs_prebuilt_cross_on_windows(
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
) -> None:
    """Uses the prebuilt cross binary on Windows hosts."""
    harness = module_harness(cross_module)
    cross_path = _register_cross_version_stub(cmd_mox)
    cross_checks = [None, cross_path]

    def fake_which(name: str) -> str | None:
        """Report ``cross`` as missing once, then present; other names are absent."""
        if name == "cross":
            return cross_checks.pop(0) if cross_checks else cross_path
        return None

    harness.patch_shutil_which(fake_which)
    harness.patch_platform("win32")

    release_call_args: list[str] = []

    def fake_release(version: str) -> bool:
        """Record the requested version and report a successful release install."""
        release_call_args.append(version)
        return True

    harness.patch_attr("install_cross_release", fake_release)

    cmd_mox.replay()
    path, ver = cross_module.ensure_cross("0.2.5")
    cmd_mox.verify()

    assert release_call_args == ["0.2.5"]
    assert path == cross_path
    assert ver == "0.2.5"
    assert all(cmd[:2] != ["cargo", "install"] for cmd in harness.calls)


def _windows_archive(case: str) -> bytes:
    """Model the two root executables shipped by cross 0.2.5."""
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w:gz") as archive:
        member = "../cross.exe" if case == "nested" else "cross.exe"
        names = ["cross-util.exe", member]
        if case == "extra":
            names.append("unexpected.exe")
        if case == "duplicate":
            names.append(member)
        for name in names:
            info = tarfile.TarInfo(name)
            data = name.encode()
            if case == "link" and name == member:
                info.type = tarfile.SYMTYPE
                info.linkname = "cross-util.exe"
                data = b""
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return payload.getvalue()


@pytest.mark.parametrize(
    ("case", "success"),
    [
        ("valid", True),
        ("mismatch", False),
        ("wrong-version", False),
        ("probe-failure", False),
        ("nested", False),
        ("duplicate", False),
        ("extra", False),
        ("link", False),
        ("corrupt", False),
        ("unknown", False),
    ],
)
def test_install_cross_release(
    cross_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    case: str,
    *,
    success: bool,
) -> None:
    """Only a matching digest, root executable and version permit replacement."""
    payload = _windows_archive(case)
    if case == "corrupt":
        payload = b"invalid archive"
    calls: list[str] = []
    probes: list[str] = []

    def download(url: str, destination: Path) -> None:
        """Supply the synthetic archive at the official URL boundary."""
        calls.append(url)
        destination.write_bytes(payload)

    def probe(
        executable: str, args: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        """Simulate the Windows version command on every host."""
        assert args == ["--version"]
        probes.append(executable)
        version = "0.2.4" if case == "wrong-version" else "0.2.5"
        return subprocess.CompletedProcess(
            [executable, *args],
            int(case == "probe-failure"),
            stdout=f"cross {version}\n",
        )

    monkeypatch.setattr(cross_module.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(cross_module, "_download_https", download)
    monkeypatch.setattr(cross_module, "run_validated", probe)
    if case != "mismatch":
        monkeypatch.setitem(
            cross_module._WINDOWS_SHA256, "0.2.5", hashlib.sha256(payload).hexdigest()
        )
    installed = tmp_path / ".cargo" / "bin" / "cross.exe"
    installed.parent.mkdir(parents=True)
    installed.write_bytes(b"old")
    version = "0.2.6" if case == "unknown" else "0.2.5"
    if success:
        assert cross_module.install_cross_release(version)
    else:
        with pytest.raises(cross_module.typer.Exit) as error:
            cross_module.install_cross_release(version)
        assert error.value.exit_code == 1
    assert installed.read_bytes() == (b"cross.exe" if success else b"old")
    assert len(probes) == int(case in {"valid", "wrong-version", "probe-failure"})
    expected = "https://github.com/cross-rs/cross/releases/download/v0.2.5/cross-x86_64-pc-windows-msvc.tar.gz"
    assert calls == ([] if case == "unknown" else [expected])


@pytest.mark.parametrize("status", [403, 404, 410, 503])
def test_windows_archive_availability(
    cross_install_context: CrossInstallContext,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    status: int,
) -> None:
    """Use locked Cargo only on archive absence or server outage."""
    cross_module = cross_install_context.cross_module
    harness = cross_install_context.module_harness(cross_module)
    harness.patch_shutil_which(lambda _: None)
    harness.patch_platform("win32")
    harness.monkeypatch.setattr(cross_module.Path, "home", lambda: tmp_path)

    def unavailable(url: str, _destination: Path) -> None:
        """Simulate the provider rejecting an archive request."""
        raise urllib.error.HTTPError(url, status, "unavailable", Message(), None)

    harness.patch_attr("_download_https", unavailable)
    harness.patch_run_cmd()
    if status == 403:
        with pytest.raises(cross_module.typer.Exit):
            cross_module.ensure_cross("0.2.5")
        assert not harness.calls
    else:
        cross_module.ensure_cross("0.2.5")
        (install,) = harness.calls
        assert install[0] in {"cargo", "cargo.exe"}
        assert install[1:] == ["install", "cross", "--locked", "--version", "0.2.5"]
        assert "Falling back to locked Cargo installation" in capsys.readouterr().err


@CMD_MOX_UNSUPPORTED
def test_installs_cross_without_container_runtime(
    cross_install_context: CrossInstallContext,
    cmd_mox: CmdMox,
) -> None:
    """Installs cross even when no container runtime is available."""
    main_module = cross_install_context.main_module
    cross_module = cross_install_context.cross_module
    module_harness = cross_install_context.module_harness
    setup_manifest = cross_install_context.setup_manifest

    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)
    app_env.patch_attr("_resolve_manifest_path", lambda: setup_manifest)
    app_env.patch_attr("ensure_cross", cross_module.ensure_cross)

    default_toolchain = main_module.DEFAULT_TOOLCHAIN
    rustup_stdout = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
    cross_path = _register_cross_version_stub(cmd_mox)
    rustup_path = _register_rustup_toolchain_stub(cmd_mox, rustup_stdout)
    cross_checks = [None, cross_path]

    def fake_which(name: str) -> str | None:
        """Return None on the first ``cross`` lookup, then the stub path.

        Return the rustup stub for ``rustup``, and None for docker and podman.
        """
        if name == "cross":
            return cross_checks.pop(0) if cross_checks else cross_path
        if name in {"docker", "podman"}:
            return None
        return rustup_path if name == "rustup" else None

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)
    cross_env.patch_run_cmd()
    app_env.patch_run_cmd()

    cmd_mox.replay()
    main_module.main("x86_64-unknown-linux-gnu", default_toolchain)
    cmd_mox.verify()

    install = next(
        cmd for cmd in cross_env.calls if cmd[:3] == ["cargo", "install", "cross"]
    )
    assert "--locked" in install
    idx = install.index("--version")
    assert install[idx + 1] == "0.2.5"
    build_cmd = app_env.calls[-1]
    assert build_cmd[0] == "cargo"
    assert build_cmd[1] == f"+{default_toolchain}-x86_64-unknown-linux-gnu"
    # Ensure no container runtime calls were attempted
    assert all(cmd[0] not in {"docker", "podman"} for cmd in app_env.calls)
    assert all(cmd[0] not in {"docker", "podman"} for cmd in cross_env.calls)


@CMD_MOX_UNSUPPORTED
def test_falls_back_to_git_when_crates_io_unavailable(
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    cmd_mox: CmdMox,
) -> None:
    """Falls back to git install when crates.io is unavailable."""
    harness = module_harness(cross_module)
    cross_path = _register_cross_version_stub(cmd_mox)
    cross_checks = [None, cross_path]

    def run_cmd_side_effect(cmd: list[str]) -> None:
        """Fail the first recorded install so the git fallback runs."""
        if len(harness.calls) == 1:
            raise cross_module.ProcessExecutionError(cmd, 1, "", "")
        return

    def fake_which(name: str) -> str | None:
        """Return None on the first ``cross`` lookup, then the stub path.

        Return None for every other name.
        """
        if name == "cross":
            return cross_checks.pop(0) if cross_checks else cross_path
        return None

    harness.patch_run_cmd(run_cmd_side_effect)
    harness.patch_shutil_which(fake_which)

    cmd_mox.replay()
    path, ver = cross_module.ensure_cross("0.2.5")
    cmd_mox.verify()

    assert len(harness.calls) == 2
    first, second = harness.calls
    # First attempt was crates.io
    assert "--git" not in first
    assert "--tag" not in first
    # Second attempt is the git fallback with a tag
    assert "--git" in second
    assert "--tag" in second
    assert "v0.2.5" in second
    assert path == cross_path
    assert ver == "0.2.5"


def test_falls_back_to_cargo_when_runtime_unusable(
    main_module: ModuleType,
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    setup_manifest: Path,
) -> None:
    """Falls back to cargo when docker exists but is unusable."""
    _ = setup_manifest
    cross_env = module_harness(cross_module)
    app_env = module_harness(main_module)

    docker_path = "/usr/bin/docker"
    cross_path = "/usr/bin/cross"
    rustup_path = "/usr/bin/rustup"

    def fake_which(name: str) -> str | None:
        """Report docker, cross and rustup as present and other names as absent."""
        if name == "docker":
            return docker_path
        if name == "cross":
            return cross_path
        return rustup_path if name == "rustup" else None

    cross_env.patch_shutil_which(fake_which)
    app_env.patch_shutil_which(fake_which)
    app_env.patch_attr("ensure_cross", lambda *_: (cross_path, "0.2.5"))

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
        """Fail the docker probe and answer toolchain and cross queries."""
        _ = allowed_names
        cmd = [executable, *args]
        if executable == docker_path:
            return subprocess.CompletedProcess(cmd, 1, stdout="")
        if len(cmd) > 1 and cmd[1] == "toolchain":
            output = f"{default_toolchain}-x86_64-unknown-linux-gnu\n"
            return subprocess.CompletedProcess(cmd, 0, stdout=output)
        return subprocess.CompletedProcess(cmd, 0, stdout="cross 0.2.5\n")

    cross_env.patch_subprocess_run(fake_run)
    app_env.patch_subprocess_run(fake_run)

    main_module.main("x86_64-unknown-linux-gnu", default_toolchain)

    assert any(cmd[0] == "cargo" for cmd in app_env.calls)
    assert all(cmd[0] != "cross" for cmd in app_env.calls)


def test_returns_none_when_install_fails_on_windows(
    cross_module: ModuleType,
    module_harness: HarnessFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Returns None when cross installation fails on Windows."""
    harness = module_harness(cross_module)

    def failing_run_cmd(cmd: list[str]) -> None:
        """Raise a ``ProcessExecutionError`` for every install attempt."""
        raise cross_module.ProcessExecutionError(cmd, 1, "", "install failed")

    harness.patch_run_cmd(failing_run_cmd)
    harness.patch_attr("install_cross_release", lambda _: False)
    harness.patch_shutil_which(lambda name: None)
    harness.patch_platform("win32")

    path, ver = cross_module.ensure_cross("0.2.5")

    assert len(harness.calls) == 2
    assert path is None
    assert ver is None
    io = capsys.readouterr()
    msg = io.err.lower()
    assert "warning" in msg
    assert "cross install failed; continuing without cross" in msg
