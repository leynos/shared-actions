"""Package candidate archives and offer them to a consumer as a Git repository.

A `[patch]` by path is local code to Cargo, so the crate's own lint levels
apply to it. A Git dependency has its lints capped, as a registry dependency
does, so the consumer sees what a registry consumer would see.
"""

from __future__ import annotations

import dataclasses as dc
import hashlib
import json
import os
import tarfile
import typing as typ
from pathlib import Path

from fc_declaration import is_library, is_publishable
from fc_model import FreshConsumerError
from fc_toolchain import clean_environment, run

if typ.TYPE_CHECKING:
    from fc_model import Json
    from fc_toolchain import Cargo


@dc.dataclass(frozen=True)
class Candidate:
    """One unpacked archive offered for publication."""

    name: str
    version: str
    sha256: str
    root: Path
    package: Json


def workspace_packages(cargo: Cargo, manifest: Path, cwd: Path) -> list[Json]:
    """Return the workspace members that *manifest* belongs to."""
    output = cargo.require(
        cwd,
        "metadata",
        "--no-deps",
        "--format-version",
        "1",
        "--manifest-path",
        str(manifest),
    )
    return json.loads(output)["packages"]


def _local_members(package: Json, members: typ.Mapping[str, Json]) -> list[str]:
    """Return the publishable members that *package* needs to be built."""
    return [
        d["name"]
        for d in package["dependencies"]
        if d.get("path") and d["kind"] != "dev" and d["name"] in members
    ]


def release_set(packages: list[Json]) -> list[str]:
    """Return the publishable libraries and the members they depend on."""
    members = {p["name"]: p for p in packages if is_publishable(p)}
    pending = [name for name, p in members.items() if is_library(p)]
    chosen: set[str] = set()
    while pending:
        name = pending.pop()
        if name not in chosen:
            chosen.add(name)
            pending.extend(_local_members(members[name], members))
    return sorted(chosen)


def package_workspace(
    cargo: Cargo, manifest: Path, names: list[str], work: Path
) -> list[Path]:
    """Package *names* together and return their archives."""
    target = work / "package-target"
    selected = [flag for name in names for flag in ("-p", name)]
    cargo.require(
        work,
        "package",
        "--manifest-path",
        str(manifest),
        "--no-verify",
        "--allow-dirty",
        "--exclude-lockfile",
        "--target-dir",
        str(target),
        *selected,
    )
    return sorted((target / "package").glob("*.crate"))


def _require_one_tree(names: list[str], archive: str, root: str) -> None:
    """Refuse an archive that would write outside its package directory."""
    strays = [n for n in names if Path(n).parts[:1] != (root,)]
    if strays or not names:
        message = f"{archive} is not a single {root}/ tree"
        raise FreshConsumerError(message)


def _unpack(archive: Path, destination: Path) -> Path:
    """Unpack one `.crate` archive and return its package directory."""
    root = destination / archive.name.removesuffix(".crate")
    try:
        with tarfile.open(archive, "r:gz") as tar:
            _require_one_tree(tar.getnames(), archive.name, root.name)
            tar.extractall(destination, filter="data")
    except (OSError, tarfile.TarError) as error:
        message = f"{archive.name} cannot be unpacked: {error}"
        raise FreshConsumerError(message) from error
    return root


def digest(archive: Path) -> str:
    """Return the `sha256:` digest of an archive."""
    with archive.open("rb") as handle:
        return "sha256:" + hashlib.file_digest(handle, "sha256").hexdigest()


def load_candidates(
    cargo: Cargo, archives: list[Path], repository: Path
) -> dict[str, Candidate]:
    """Unpack *archives* into *repository* and describe each package."""
    if not archives:
        message = "there are no .crate archives to check"
        raise FreshConsumerError(message)
    repository.mkdir()
    candidates: dict[str, Candidate] = {}
    for archive in archives:
        root = _unpack(archive, repository)
        (package,) = workspace_packages(cargo, root / "Cargo.toml", repository)
        name = package["name"]
        if name in candidates:
            message = f"{name} has more than one archive"
            raise FreshConsumerError(message)
        candidates[name] = Candidate(
            name, package["version"], digest(archive), root, package
        )
    return candidates


def commit_repository(cargo: Cargo, repository: Path) -> str:
    """Commit the unpacked archives and return the repository URL."""
    env = clean_environment(os.environ, cargo.cargo_home, cargo.toolchain)
    env |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    git = [
        "git",
        "-c",
        "user.name=fresh-consumer",
        "-c",
        "user.email=fresh-consumer@invalid",
        "-c",
        "core.autocrlf=false",
    ]
    for arguments in (
        ["init", "--quiet", "--initial-branch=main"],
        ["add", "--all", "--force"],
        ["commit", "--quiet", "--message=candidate"],
    ):
        result = run([*git, *arguments], repository, env)
        if result.returncode != 0:
            message = f"git {arguments[0]} failed: {result.stderr.strip()}"
            raise FreshConsumerError(message)
    return repository.resolve().as_uri()
