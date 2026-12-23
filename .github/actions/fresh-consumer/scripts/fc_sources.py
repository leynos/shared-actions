"""Find the libraries a source offers: packaged archives or published releases."""

from __future__ import annotations

import dataclasses as dc
import json
import typing as typ

from fc_archives import (
    commit_repository,
    load_candidates,
    package_workspace,
    release_set,
)
from fc_metadata import graph_record, workspace_packages
from fc_model import FreshConsumerError

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from fc_check import Request, Runtime
    from fc_model import Json
    from fc_records import Package


@dc.dataclass(frozen=True)
class Offer:
    """One library offered for checking, from any source.

    Attributes
    ----------
    package:
        What its manifest says.
    root:
        Where its packaged files are.
    sha256:
        Its archive's digest, when it came from one.
    """

    package: Package
    root: Path
    sha256: str | None = None


@dc.dataclass(frozen=True)
class Release:
    """What the libraries of one run are released with.

    Attributes
    ----------
    versions:
        Candidate versions by name.
    repository:
        URL of the candidate repository.
    releasing:
        Whether these libraries are about to be published.
    archives:
        Name, version and digest of every archive, libraries or not.
    """

    versions: cabc.Mapping[str, str] = dc.field(default_factory=dict)
    repository: str = ""
    releasing: bool = False
    archives: tuple[dict[str, str], ...] = ()


def _archives(request: Request, runtime: Runtime) -> list[Path]:
    """Return the offered archives, packaging the checkout if that is the source."""
    if request.source == "candidate":
        if request.candidate_directory is None:
            message = "the candidate source needs candidate-directory"
            raise FreshConsumerError(message)
        return sorted(request.candidate_directory.glob("*.crate"))
    packaging = runtime.cargo(runtime.install(runtime.packaging))
    members = workspace_packages(packaging, request.manifest, runtime.work)
    names = release_set(members)
    if not names:
        return []
    return package_workspace(packaging, request.manifest, names, runtime.work)


def package_and_commit_candidates(
    request: Request, runtime: Runtime
) -> tuple[list[Offer], Release]:
    """Offer each packaged library, with the release set to substitute.

    This writes the archives, for the ``workspace`` source, and unpacks and
    commits them to a candidate repository in the scratch directory.

    Parameters
    ----------
    request:
        A ``workspace`` or ``candidate`` request.
    runtime:
        The scratch directory and toolchains.

    Returns
    -------
    tuple[list[Offer], Release]
        The libraries and what they are released with.

    Raises
    ------
    FreshConsumerError
        If the archives cannot be made or read.
    """
    archives = _archives(request, runtime)
    if not archives and request.source == "workspace":
        return [], Release()
    packaging = runtime.cargo(runtime.install(runtime.packaging))
    repository = runtime.work / "candidates"
    candidates = load_candidates(packaging, archives, repository)
    release = Release(
        {name: c.version for name, c in candidates.items()},
        commit_repository(repository),
        releasing=request.source == "candidate",
        archives=tuple(
            {"name": c.name, "version": c.version, "sha256": c.sha256}
            for _, c in sorted(candidates.items())
        ),
    )
    offers = [
        Offer(c.package, c.root, c.sha256)
        for _, c in sorted(candidates.items())
        if c.package.is_library
    ]
    return offers, release


def fetch_published(runtime: Runtime, spec: str, index: int) -> Offer:
    """Fetch one published release from crates.io and describe it.

    Parameters
    ----------
    runtime:
        The scratch directory and toolchains.
    spec:
        ``name`` or ``name@version``.
    index:
        The entry's position, which names its probe directory.

    Returns
    -------
    Offer
        The release, as downloaded.

    Raises
    ------
    FreshConsumerError
        If the entry is malformed or cannot be resolved.
    """
    name, _, version = spec.partition("@")
    if not name.replace("-", "").replace("_", "").isalnum():
        message = f"{spec!r} is not a name or name@version"
        raise FreshConsumerError(message)
    probe = runtime.work / "probes" / str(index)
    (probe / "src").mkdir(parents=True)
    (probe / "src" / "lib.rs").touch()
    requirement = json.dumps(f"={version}" if version else "*")
    (probe / "Cargo.toml").write_text(
        '[package]\nname = "fresh-consumer-probe"\nversion = "0.0.0"\n'
        'edition = "2021"\n\n[workspace]\n\n[dependencies]\n'
        f"{name} = {{ version = {requirement}, default-features = false }}\n",
        encoding="utf-8",
    )
    cargo = runtime.cargo(runtime.install(runtime.packaging))
    graph = graph_record(cargo.require(probe, "metadata", "--format-version", "1"))
    # The release may itself depend on another version of the same name.
    (package,) = [
        graph.packages[i]
        for i in graph.nodes[graph.root].direct
        if graph.packages[i].name == name
    ]
    return Offer(package, typ.cast("Path", package.manifest).parent)


def _elsewhere(package: Package) -> Json:
    """Report a library that crates.io is never asked about."""
    return {
        "name": package.name,
        "version": package.version,
        "verdict": "warning",
        "message": "its publish list excludes crates.io: not checked there",
        "selections": [],
    }


def registry_specs(request: Request, runtime: Runtime) -> tuple[list[str], list[Json]]:
    """Return what to look up on crates.io.

    Parameters
    ----------
    request:
        A ``registry`` request.
    runtime:
        The scratch directory and toolchains.

    Returns
    -------
    tuple[list[str], list[Json]]
        The entries to look up, and report entries for libraries that are not
        published there.

    Raises
    ------
    FreshConsumerError
        If the workspace cannot be read.
    """
    if request.packages:
        return list(request.packages), []
    packaging = runtime.cargo(runtime.install(runtime.packaging))
    members = workspace_packages(packaging, request.manifest, runtime.work)
    libraries = [p for p in members if p.is_publishable and p.is_library]
    specs = sorted(p.name for p in libraries if p.permits_crates_io)
    # Never looked up by name: a crates.io crate of that name is not ours.
    return specs, [_elsewhere(p) for p in libraries if not p.permits_crates_io]
