"""Stand-ins for Cargo, so that tests of decisions never resolve or build."""

from __future__ import annotations

import json
import subprocess
import sys
import typing as typ
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from fc_toolchain import Toolchain

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def done(
    stdout: str = "", code: int = 0, stderr: str = ""
) -> subprocess.CompletedProcess:
    """Return a finished command.

    Parameters
    ----------
    stdout, code, stderr:
        What it printed and how it exited.

    Returns
    -------
    subprocess.CompletedProcess
        The result.
    """
    return subprocess.CompletedProcess([], code, stdout, stderr)


class FakeCargo:
    """A Cargo that answers each subcommand from a table.

    Parameters
    ----------
    answers:
        Result, or exception to raise, by subcommand.
    """

    def __init__(self, answers: cabc.Mapping[str, object]) -> None:
        """Start with the prepared answers."""
        self.answers = answers
        self.calls: list[str] = []
        self.toolchain = Toolchain("1.94.0", Path("cargo"))
        self.cargo_home = Path("home")

    def __call__(self, cwd: Path, *arguments: str) -> subprocess.CompletedProcess:
        """Record the subcommand and give its answer.

        Parameters
        ----------
        cwd:
            Ignored.
        *arguments:
            Cargo's arguments.

        Returns
        -------
        subprocess.CompletedProcess
            The prepared result, success by default.

        Raises
        ------
        Exception
            When the answer is one.
        """
        self.calls.append(arguments[0])
        answer = self.answers.get(arguments[0], done())
        if isinstance(answer, Exception):
            raise answer
        return typ.cast("subprocess.CompletedProcess", answer)

    def require(self, cwd: Path, *arguments: str) -> str:
        """Return the answer's standard output.

        Parameters
        ----------
        cwd:
            Ignored.
        *arguments:
            Cargo's arguments.

        Returns
        -------
        str
            Standard output.
        """
        return self(cwd, *arguments).stdout


def metadata(*packages: tuple[str, str, str | None], direct: list[str]) -> str:
    """Return `cargo metadata` output for a consumer of some packages.

    Parameters
    ----------
    *packages:
        Name, version and `rust-version` of each.
    direct:
        Identifiers, ``name version``, the consumer depends on.

    Returns
    -------
    str
        The JSON document.
    """
    listed = [
        {
            "id": f"{name} {version}",
            "name": name,
            "version": version,
            "rust_version": rust,
            "source": "sparse+https://index.crates.io/",
            "manifest_path": f"/registry/{name}-{version}/Cargo.toml",
        }
        for name, version, rust in packages
    ]
    root = {"id": "root", "name": "root", "version": "0.0.0"}
    edges = [{"pkg": i, "dep_kinds": [{"kind": None}]} for i in direct]
    nodes = [{"id": "root", "deps": edges}] + [{"id": p["id"]} for p in listed]
    return json.dumps(
        {"packages": [root, *listed], "resolve": {"root": "root", "nodes": nodes}}
    )
