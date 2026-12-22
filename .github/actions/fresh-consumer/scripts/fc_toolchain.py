"""Run Cargo on an exact toolchain, in an environment the caller cannot shape."""

from __future__ import annotations

import dataclasses as dc
import os
import re
import subprocess
import typing as typ
from pathlib import Path

from fc_model import FreshConsumerError, version_tuple

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# Every variable that can select a compiler, a toolchain, a resolver policy or
# compiler flags. `CARGO_HOME` is replaced, so its configuration is not read.
_SCRUBBED = re.compile(r"^(CARGO|RUSTC|RUSTDOC|RUSTFLAGS|RUSTUP_TOOLCHAIN|PYTEST_)")
_TIMEOUT_SECONDS = 1800


@dc.dataclass(frozen=True)
class Toolchain:
    """An installed toolchain's version and `cargo` executable."""

    version: str
    cargo: Path

    @property
    def triple(self) -> tuple[int, int, int]:
        """Return the version as a comparable triple."""
        return version_tuple(self.version)


def install_toolchain(version: str) -> Toolchain:
    """Install *version* with rustup and locate its `cargo`."""
    install = ["rustup", "toolchain", "install", version, "--profile", "minimal"]
    which = ["rustup", "which", "--toolchain", version, "cargo"]
    for command in ([*install, "--no-self-update"], which):
        result = run(command, Path.cwd(), dict(os.environ))
        if result.returncode != 0:
            message = f"{' '.join(command)} failed: {result.stderr.strip()[-500:]}"
            raise FreshConsumerError(message)
    return Toolchain(version, Path(result.stdout.strip()))


def clean_environment(
    inherited: cabc.Mapping[str, str], cargo_home: Path, toolchain: Toolchain
) -> dict[str, str]:
    """Return the environment a Cargo command runs in.

    Examples
    --------
    >>> env = clean_environment(
    ...     {"RUSTFLAGS": "-D x", "CARGO_BUILD_RUSTC": "r", "PATH": "/bin"},
    ...     Path("/h"),
    ...     Toolchain("1.94.0", Path("/t/bin/cargo")),
    ... )
    >>> sorted(env), env["PATH"]
    (['CARGO_HOME', 'PATH'], '/t/bin:/bin')
    """
    kept = {k: v for k, v in inherited.items() if not _SCRUBBED.match(k)}
    path = os.pathsep.join([str(toolchain.cargo.parent), kept.get("PATH", "")])
    return {**kept, "CARGO_HOME": str(cargo_home), "PATH": path}


def run(
    command: list[str], cwd: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run one command and capture its output without raising on failure."""
    try:
        return subprocess.run(  # noqa: S603,TID251 - fixed argv, stdlib-only action
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        message = f"{command[0]} could not be run: {error}"
        raise FreshConsumerError(message) from error


@dc.dataclass(frozen=True)
class Cargo:
    """One toolchain's Cargo, bound to an isolated home."""

    toolchain: Toolchain
    cargo_home: Path

    def __call__(self, cwd: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
        """Run `cargo` with *arguments* from *cwd*.

        Cargo reads configuration from the working directory upwards, so *cwd*
        is always a directory the action created.
        """
        env = clean_environment(os.environ, self.cargo_home, self.toolchain)
        return run([str(self.toolchain.cargo), *arguments], cwd, env)

    def require(self, cwd: Path, *arguments: str) -> str:
        """Run `cargo` and return its standard output, raising on failure."""
        result = self(cwd, *arguments)
        if result.returncode != 0:
            message = (
                f"cargo {arguments[0]} failed on {self.toolchain.version}:\n"
                f"{result.stderr.strip()[-3000:]}"
            )
            raise FreshConsumerError(message)
        return result.stdout
