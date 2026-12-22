"""Find the libraries a source offers: packaged archives or published releases."""

from __future__ import annotations

import dataclasses as dc
import json
import typing as typ
from pathlib import Path

from fc_archives import (
    commit_repository,
    load_candidates,
    package_workspace,
    release_set,
    workspace_packages,
)
from fc_declaration import is_library, is_publishable, permits_crates_io
from fc_model import FreshConsumerError

if typ.TYPE_CHECKING:
    from fc_check import Request, Runtime
    from fc_model import Json


@dc.dataclass(frozen=True)
class Offer:
    """One library offered for checking, from any source."""

    package: Json
    root: Path
    sha256: str | None = None


@dc.dataclass(frozen=True)
class Release:
    """What the libraries of one run are released with."""

    versions: typ.Mapping[str, str] = dc.field(default_factory=dict)
    repository: str = ""
    #: Whether these libraries are about to be published.
    releasing: bool = False


def _archives(request: Request, runtime: Runtime) -> list[Path]:
    """Return the offered archives, packaging the checkout if that is the source."""
    if request.source == "candidate":
        if request.candidate_directory is None:
            message = "the candidate source needs candidate-directory"
            raise FreshConsumerError(message)
        return sorted(request.candidate_directory.glob("*.crate"))
    packaging = runtime.cargo(runtime.packaging)
    members = workspace_packages(packaging, request.manifest, runtime.work)
    names = release_set(members)
    if not names:
        return []
    return package_workspace(packaging, request.manifest, names, runtime.work)


def from_archives(request: Request, runtime: Runtime) -> tuple[list[Offer], Release]:
    """Offer each packaged library, with the release set to substitute."""
    archives = _archives(request, runtime)
    if not archives and request.source == "workspace":
        return [], Release()
    packaging = runtime.cargo(runtime.packaging)
    repository = runtime.work / "candidates"
    candidates = load_candidates(packaging, archives, repository)
    release = Release(
        {name: c.version for name, c in candidates.items()},
        commit_repository(packaging, repository),
        releasing=request.source == "candidate",
    )
    offers = [
        Offer(c.package, c.root, c.sha256)
        for _, c in sorted(candidates.items())
        if is_library(c.package)
    ]
    return offers, release


def published(runtime: Runtime, spec: str, index: int) -> Offer:
    """Fetch one published release from crates.io and describe it."""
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
    cargo = runtime.cargo(runtime.packaging)
    graph = json.loads(cargo.require(probe, "metadata", "--format-version", "1"))
    (package,) = [p for p in graph["packages"] if p["name"] == name]
    return Offer(package, Path(package["manifest_path"]).parent)


def _elsewhere(package: Json) -> Json:
    """Report a library that crates.io is never asked about."""
    return {
        "name": package["name"],
        "version": package["version"],
        "verdict": "warning",
        "message": "its publish list excludes crates.io: not checked there",
        "selections": [],
    }


def registry_specs(request: Request, runtime: Runtime) -> tuple[list[str], list[Json]]:
    """Return what to look up on crates.io, and what is not looked up there."""
    if request.packages:
        return list(request.packages), []
    packaging = runtime.cargo(runtime.packaging)
    members = workspace_packages(packaging, request.manifest, runtime.work)
    libraries = [p for p in members if is_publishable(p) and is_library(p)]
    specs = sorted(p["name"] for p in libraries if permits_crates_io(p))
    # Never looked up by name: a crates.io crate of that name is not ours.
    return specs, [_elsewhere(p) for p in libraries if not permits_crates_io(p)]
