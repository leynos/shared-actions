"""Command doubles shared by nfpm installer and package CLI unit tests.

The bound command proxy supplies argument rendering to both suites. The
fake downloader writes authored archive/checksum data without executing
external tools or changing the process environment.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from plumbum.commands.processes import ProcessExecutionError

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class _FakeBoundCommand:
    """Minimal plumbum-like command proxy for unit tests."""

    def __init__(
        self,
        name: str,
        args: tuple[object, ...] = (),
        *,
        host_os: str = "Linux",
        host_arch: str = "x86_64",
    ) -> None:
        """Store the command *name* and the arguments bound so far."""
        self._name = name
        self._args = tuple(args)
        self._host_os = host_os
        self._host_arch = host_arch

    def __getitem__(self, args: object) -> _FakeBoundCommand:
        """Return a new command with *args* appended to the bound ones."""
        if not isinstance(args, tuple):
            args = (args,)
        return _FakeBoundCommand(
            self._name,
            self._args + tuple(args),
            host_os=self._host_os,
            host_arch=self._host_arch,
        )

    def formulate(self) -> list[str]:
        """Return the argv, rendering paths in POSIX form."""
        result = [self._name]
        for arg in self._args:
            if isinstance(arg, Path):
                result.append(arg.as_posix())
            else:
                result.append(str(arg))
        return result


class _FakeLocal:
    """Lightweight shim emulating ``plumbum.local`` for unit tests."""

    def __init__(self, *, host_os: str = "Linux", host_arch: str = "x86_64") -> None:
        """Set explicit uname values for tests of platform selection."""
        self.host_os = host_os
        self.host_arch = host_arch

    def __getitem__(self, name: str) -> _FakeBoundCommand:
        """Return a command proxy for *name*."""
        return _FakeBoundCommand(name, host_os=self.host_os, host_arch=self.host_arch)


def _write_fake_nfpm_download(
    argv: list[str], checksum_text: str | None, *, fail_checksums: bool
) -> None:
    """Write the requested fake archive or checksum download, preserving failures."""
    output_idx = argv.index("-o") + 1
    output_path = Path(argv[output_idx])
    if output_path.name != "checksums.txt":
        output_path.write_bytes(b"dummy nfpm archive")
        return
    if fail_checksums:
        raise ProcessExecutionError(argv, 1, "", "not found")
    output_path.write_text(checksum_text or "", encoding="utf-8")


def _make_fake_run_cmd(
    *,
    checksum_text: str | None = None,
    fail_checksums: bool = False,
) -> cabc.Callable[..., str]:
    """Return a ``run_cmd`` stub that emulates the nfpm download flow."""

    def fake_run_cmd(cmd: _FakeBoundCommand, *args: object, **kwargs: object) -> str:
        """Emulate ``uname``, ``curl``, ``tar`` and ``install``; fail on others."""
        argv = [str(part) for part in cmd.formulate()]
        name = Path(argv[0]).name
        if name == "uname":
            if "-m" in argv:
                return cmd._host_arch
            if "-s" in argv:
                return cmd._host_os
            pytest.fail(f"unexpected uname invocation: {argv}")
        if name == "curl":
            _write_fake_nfpm_download(
                argv, checksum_text, fail_checksums=fail_checksums
            )
            return ""
        if name in {"tar", "install"}:
            return ""
        pytest.fail(f"unexpected command invocation: {argv}")

    return fake_run_cmd
