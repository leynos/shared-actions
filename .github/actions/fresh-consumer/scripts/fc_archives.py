"""Package candidate archives and offer them to a consumer as a Git repository.

A `[patch]` by path is local code to Cargo, so the crate's own lint levels
apply to it. A Git dependency has its lints capped, as a registry dependency
does, so the consumer sees what a registry consumer would see.
"""

from __future__ import annotations

import dataclasses as dc
import hashlib
import tarfile
import typing as typ
from pathlib import Path, PurePosixPath

from fc_metadata import workspace_packages
from fc_model import FreshConsumerError
from fc_toolchain import ISOLATED_GIT

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from fc_records import Package
    from fc_toolchain import Cargo, Git


@dc.dataclass(frozen=True)
class Candidate:
    """One unpacked archive offered for publication.

    Attributes
    ----------
    name, version:
        The package's identity.
    sha256:
        Digest of the archive.
    root:
        Where it is unpacked.
    package:
        What its packaged manifest says.
    """

    name: str
    version: str
    sha256: str
    root: Path
    package: Package


def _local_members(package: Package, members: cabc.Mapping[str, Package]) -> list[str]:
    """Return the publishable members that *package* needs to be built."""
    return [
        d.name
        for d in package.dependencies
        if d.local and d.kind != "dev" and d.name in members
    ]


def release_set(packages: cabc.Iterable[Package]) -> list[str]:
    """Return the publishable libraries and the members they depend on.

    Parameters
    ----------
    packages:
        The workspace members.

    Returns
    -------
    list[str]
        Their names, sorted.
    """
    members = {p.name: p for p in packages if p.is_publishable}
    pending = [name for name, p in members.items() if p.is_library]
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
    """Package members of a workspace together.

    Parameters
    ----------
    cargo:
        The packaging Cargo.
    manifest:
        The workspace manifest.
    names:
        The members to package.
    work:
        A scratch directory.

    Returns
    -------
    list[Path]
        The archives.

    Raises
    ------
    FreshConsumerError
        If Cargo cannot package them.
    """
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


def _stays_inside(member: tarfile.TarInfo, root: str) -> bool:
    """Return whether a member is a plain file or directory within *root*."""
    parts = PurePosixPath(member.name).parts
    plain = member.isfile() or member.isdir()
    return plain and parts[:1] == (root,) and ".." not in parts


def _unpack(archive: Path, destination: Path) -> Path:
    """Unpack one `.crate` archive and return its package directory.

    Cargo writes only regular files under one directory. Anything else could
    reach another candidate's tree, so it is refused.
    """
    root = destination / archive.stem
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            if not members or not all(_stays_inside(m, root.name) for m in members):
                message = f"{archive.name} is not a single {root.name}/ tree"
                raise FreshConsumerError(message)
            tar.extractall(destination, filter="data")
    except (OSError, tarfile.TarError) as error:
        message = f"{archive.name} cannot be unpacked: {error}"
        raise FreshConsumerError(message) from error
    return root


def digest(archive: Path) -> str:
    """Return the digest of an archive.

    Parameters
    ----------
    archive:
        The file.

    Returns
    -------
    str
        ``sha256:`` followed by the hexadecimal digest.
    """
    with archive.open("rb") as handle:
        return "sha256:" + hashlib.file_digest(handle, "sha256").hexdigest()


def load_candidates(
    cargo: Cargo, archives: list[Path], repository: Path
) -> dict[str, Candidate]:
    """Unpack archives into one directory and describe each package.

    Parameters
    ----------
    cargo:
        The Cargo that reads their manifests.
    archives:
        The `.crate` files.
    repository:
        A directory to create for them.

    Returns
    -------
    dict[str, Candidate]
        The candidates by name.

    Raises
    ------
    FreshConsumerError
        If there are none, one is unsafe or unreadable, or two share a name.
    """
    if not archives:
        message = "there are no .crate archives to check"
        raise FreshConsumerError(message)
    repository.mkdir()
    candidates: dict[str, Candidate] = {}
    for archive in archives:
        root = _unpack(archive, repository)
        (package,) = workspace_packages(cargo, root / "Cargo.toml", repository)
        if package.name in candidates:
            message = f"{package.name} has more than one archive"
            raise FreshConsumerError(message)
        candidates[package.name] = Candidate(
            package.name, package.version, digest(archive), root, package
        )
    return candidates


def _canary_source(package: str, root: Path, canary: str) -> str:
    """Read one canary from inside the packaged crate."""
    path = (root / canary).resolve()
    inside = path.is_relative_to(root.resolve())
    if inside and path.is_file():
        return path.read_text(encoding="utf-8")
    message = (
        f"{package}: canary {canary!r} is not a file in the packaged crate; add "
        "it to `package.include`"
    )
    raise FreshConsumerError(message)


def read_canaries(
    package: str, root: Path, paths: cabc.Iterable[str]
) -> dict[str, str]:
    """Read the canaries a declaration names.

    Parameters
    ----------
    package:
        The package's name, for messages.
    root:
        The unpacked crate.
    paths:
        Canary paths within it.

    Returns
    -------
    dict[str, str]
        Each path's source.

    Raises
    ------
    FreshConsumerError
        If a canary is not a file in the crate.
    """
    return {path: _canary_source(package, root, path) for path in set(paths)}


def commit_repository(repository: Path, git: Git = ISOLATED_GIT) -> str:
    """Commit the unpacked archives.

    Parameters
    ----------
    repository:
        The directory holding them.
    git:
        The Git to use.

    Returns
    -------
    str
        The repository's ``file:`` URL.

    Raises
    ------
    FreshConsumerError
        If Git fails.
    """
    identity = [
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
        if git(repository, *identity, *arguments) is None:
            message = f"git {arguments[0]} failed in the candidate repository"
            raise FreshConsumerError(message)
    return repository.resolve().as_uri()
