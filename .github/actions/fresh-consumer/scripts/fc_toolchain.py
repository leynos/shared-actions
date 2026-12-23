"""Run Cargo and Git in environments the caller cannot shape."""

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
#: Variables that make Git use a repository other than the one it is run in.
_GIT_LOCATION = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_DIR",
        "GIT_INDEX_FILE",
        "GIT_NAMESPACE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_WORK_TREE",
    }
)


@dc.dataclass(frozen=True)
class Toolchain:
    """An installed toolchain.

    Attributes
    ----------
    version:
        Its release.
    cargo:
        Its `cargo` executable.
    """

    version: str
    cargo: Path

    @property
    def triple(self) -> tuple[int, int, int]:
        """The version as a comparable triple."""
        return version_tuple(self.version)


def run(
    command: list[str], cwd: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run one command and capture its output.

    Parameters
    ----------
    command:
        The argument vector.
    cwd:
        The working directory.
    env:
        The whole environment.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The result, whatever the exit status.

    Raises
    ------
    FreshConsumerError
        If the command cannot be started or does not finish in time.
    """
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


def install_toolchain(version: str) -> Toolchain:
    """Install a toolchain with rustup and locate its `cargo`.

    Parameters
    ----------
    version:
        The exact release.

    Returns
    -------
    Toolchain
        The installed toolchain.

    Raises
    ------
    FreshConsumerError
        If rustup fails.
    """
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

    Parameters
    ----------
    inherited:
        The job's environment.
    cargo_home:
        The isolated Cargo home.
    toolchain:
        The toolchain, put first on ``PATH``.

    Returns
    -------
    dict[str, str]
        The environment without compiler and Cargo settings.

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


@dc.dataclass(frozen=True)
class Cargo:
    """One toolchain's Cargo, bound to an isolated home.

    Attributes
    ----------
    toolchain:
        The toolchain.
    cargo_home:
        The isolated home.
    """

    toolchain: Toolchain
    cargo_home: Path

    def __call__(self, cwd: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
        """Run `cargo`.

        Cargo reads configuration from the working directory upwards, so *cwd*
        is always a directory the action created.

        Parameters
        ----------
        cwd:
            The working directory.
        *arguments:
            Cargo's arguments.

        Returns
        -------
        subprocess.CompletedProcess[str]
            The result, whatever the exit status.

        Raises
        ------
        FreshConsumerError
            If Cargo cannot be run or does not finish in time.
        """
        env = clean_environment(os.environ, self.cargo_home, self.toolchain)
        return run([str(self.toolchain.cargo), *arguments], cwd, env)

    def require(self, cwd: Path, *arguments: str) -> str:
        """Run `cargo` and require success.

        Parameters
        ----------
        cwd:
            The working directory.
        *arguments:
            Cargo's arguments.

        Returns
        -------
        str
            Standard output.

        Raises
        ------
        FreshConsumerError
            If Cargo fails.
        """
        result = self(cwd, *arguments)
        if result.returncode != 0:
            message = (
                f"cargo {arguments[0]} failed on {self.toolchain.version}:\n"
                f"{result.stderr.strip()[-3000:]}"
            )
            raise FreshConsumerError(message)
        return result.stdout


@dc.dataclass(frozen=True)
class Git:
    """Git, told never to prompt.

    The job's variables that point Git at a repository are always dropped, so
    that the directory given decides which repository is used.

    Attributes
    ----------
    settings:
        Environment variables added to the job's own.
    isolated:
        Whether to drop every ``GIT_`` variable the job has.
    """

    settings: cabc.Mapping[str, str] = dc.field(default_factory=dict)
    isolated: bool = False

    def __call__(self, cwd: Path, *arguments: str) -> str | None:
        """Run `git`.

        Parameters
        ----------
        cwd:
            The working directory.
        *arguments:
            Git's arguments.

        Returns
        -------
        str | None
            Standard output, or ``None`` when Git fails or cannot be run.
        """
        inherited = {
            name: value
            for name, value in os.environ.items()
            if name not in _GIT_LOCATION
            and not (self.isolated and name.startswith("GIT_"))
        }
        env = {**inherited, "GIT_TERMINAL_PROMPT": "0", **self.settings}
        try:
            result = run(["git", *arguments], cwd, env)
        except FreshConsumerError:
            return None
        return result.stdout if result.returncode == 0 else None


#: A Git that reads nothing of the user's or the system's configuration, for
#: repositories the action creates itself.
ISOLATED_GIT = Git(
    {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}, isolated=True
)
