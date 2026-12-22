"""Check every library that a source offers, and assemble the report."""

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
from fc_changes import reason_to_skip
from fc_consumer import (
    Cargos,
    Subject,
    check_selection,
    needs_newer_control,
    sibling_requirements,
)
from fc_declaration import (
    is_library,
    is_publishable,
    parse_declaration,
    permits_crates_io,
)
from fc_model import (
    PACKAGING_TOOLCHAIN,
    FreshConsumerError,
    exact_toolchain,
)
from fc_toolchain import Cargo, install_toolchain

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from fc_model import Json
    from fc_toolchain import Toolchain

SOURCES = ("workspace", "candidate", "registry")


@dc.dataclass(frozen=True)
class Request:
    """What to check. Every field locates something; none weakens the check."""

    source: str
    manifest: Path
    candidate_directory: Path | None = None
    packages: tuple[str, ...] = ()
    #: The pull request's base commit, empty when unknown; ``None`` when this
    #: is not a pull request.
    base: str | None = None


@dc.dataclass(frozen=True)
class Runtime:
    """The scratch directory and toolchains a check runs with."""

    work: Path
    toolchain: cabc.Callable[[str], Toolchain] = install_toolchain
    packaging: str = PACKAGING_TOOLCHAIN
    #: Configuration for the isolated `CARGO_HOME`. Only the tests set it, to
    #: stand a synthetic registry in for crates.io; no action input reaches it.
    test_config: str = ""

    def cargo(self, version: str) -> Cargo:
        """Return *version*'s Cargo with this check's isolated home."""
        home = self.work / "cargo-home"
        home.mkdir(parents=True, exist_ok=True)
        if self.test_config:
            (home / "config.toml").write_text(self.test_config, encoding="utf-8")
        return Cargo(self.toolchain(version), home)


@dc.dataclass(frozen=True)
class _Offer:
    """One library offered for checking, from any source."""

    package: Json
    root: Path
    sha256: str | None = None


def _check_library(
    runtime: Runtime,
    offer: _Offer,
    release: typ.Mapping[str, str],
    repository: str,
    *,
    releasing: bool,
) -> Json:
    """Check one library's declared selections."""
    package = offer.package
    name = package["name"]
    result: Json = {
        "name": name,
        "version": package["version"],
        "rust_version": package["rust_version"],
        "sha256": offer.sha256,
        "selections": [],
        "exclusions": [],
    }
    declaration = parse_declaration(package)
    if declaration is None:
        message = "declares no package.metadata.df12.consumer table"
        return result | {
            "verdict": "fail" if releasing else "warning",
            "message": message,
        }
    result["no_default_features"] = any(
        not s.default_features and s.name == "no-default-features"
        for s in declaration.selections
    )
    result["exclusions"] = [
        {"feature": feature, "reason": reason}
        for feature, reason in declaration.exclusions
    ]
    floor = package["rust_version"]
    if not floor:
        return result | {
            "verdict": "fail",
            "message": "declares no rust-version, so there is no floor to check",
        }
    version = exact_toolchain(floor)
    floor_cargo = runtime.cargo(version)
    control = (
        runtime.cargo(runtime.packaging) if needs_newer_control(floor) else floor_cargo
    )
    cargos = Cargos(floor_cargo, control)
    subject = Subject(
        name=name,
        version=package["version"],
        floor=floor,
        root=offer.root,
        declaration=declaration,
        release=release,
        siblings=sibling_requirements(package, declaration.siblings, release),
        repository=repository,
    )
    for index, selection in enumerate(declaration.selections):
        work = runtime.work / "cells" / f"{name}-{index}"
        result["selections"].append(check_selection(cargos, work, subject, selection))
    passed = all(s["verdict"] == "pass" for s in result["selections"])
    return result | {"verdict": "pass" if passed else "fail"}


def _guarded(check: cabc.Callable[[], Json], name: str) -> Json:
    """Report one library's named error without losing the others' results."""
    try:
        return check()
    except FreshConsumerError as error:
        return {
            "name": name,
            "verdict": "fail",
            "message": str(error),
            "selections": [],
        }


def _from_archives(request: Request, runtime: Runtime) -> list[Json]:
    """Check libraries from packaged archives, substituting the release set."""
    packaging = runtime.cargo(runtime.packaging)
    if request.source == "candidate":
        if request.candidate_directory is None:
            message = "the candidate source needs candidate-directory"
            raise FreshConsumerError(message)
        archives = sorted(request.candidate_directory.glob("*.crate"))
    else:
        members = workspace_packages(packaging, request.manifest, runtime.work)
        names = release_set(members)
        if not names:
            return []
        archives = package_workspace(packaging, request.manifest, names, runtime.work)
    repository_path = runtime.work / "candidates"
    candidates = load_candidates(packaging, archives, repository_path)
    repository = commit_repository(packaging, repository_path)
    release = {name: c.version for name, c in candidates.items()}
    return [
        _guarded(
            lambda c=candidate: _check_library(
                runtime,
                _Offer(c.package, c.root, c.sha256),
                release,
                repository,
                releasing=request.source == "candidate",
            ),
            name,
        )
        for name, candidate in sorted(candidates.items())
        if is_library(candidate.package)
    ]


def _published(runtime: Runtime, spec: str, index: int) -> _Offer:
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
    root = Path(package["manifest_path"]).parent
    return _Offer(package, root)


def _from_registry(request: Request, runtime: Runtime) -> list[Json]:
    """Check published releases, with no substitution."""
    specs = list(request.packages)
    elsewhere: list[Json] = []
    if not specs:
        packaging = runtime.cargo(runtime.packaging)
        members = workspace_packages(packaging, request.manifest, runtime.work)
        libraries = [p for p in members if is_publishable(p) and is_library(p)]
        specs = sorted(p["name"] for p in libraries if permits_crates_io(p))
        # Never looked up by name: a crates.io crate of that name is not ours.
        elsewhere = [
            {
                "name": p["name"],
                "version": p["version"],
                "verdict": "warning",
                "message": "its publish list excludes crates.io: not checked there",
                "selections": [],
            }
            for p in libraries
            if not permits_crates_io(p)
        ]

    def check_one(spec: str, index: int) -> Json:
        """Fetch and check one published library."""
        offer = _published(runtime, spec, index)
        if not offer.package["rust_version"]:
            return {
                "name": offer.package["name"],
                "version": offer.package["version"],
                "rust_version": None,
                "verdict": "fail",
                "message": "the published release declares no rust-version",
                "selections": [],
            }
        return _check_library(runtime, offer, {}, "", releasing=False)

    return elsewhere + [
        _guarded(lambda s=spec, i=index: check_one(s, i), spec)
        for index, spec in enumerate(specs)
    ]


def check(request: Request, runtime: Runtime) -> Json:
    """Check every library the request's source offers.

    Parameters
    ----------
    request:
        Where the packages come from.
    runtime:
        The scratch directory and toolchains.

    Returns
    -------
    Json
        The report. Its ``verdict`` is ``fail`` when any library fails.

    Raises
    ------
    FreshConsumerError
        If the source cannot be read at all.
    """
    if request.source not in SOURCES:
        message = f"source must be one of {', '.join(SOURCES)}"
        raise FreshConsumerError(message)
    runtime.work.mkdir(parents=True, exist_ok=True)
    report: Json = {"schema_version": 1, "source": request.source}
    # Only a checkout in a pull request may be skipped: a release or a
    # scheduled run always checks.
    if request.source == "workspace" and request.base is not None:
        skipped = reason_to_skip(
            runtime.cargo(runtime.packaging),
            request.manifest,
            runtime.work,
            request.base,
        )
        if skipped:
            return report | {"libraries": [], "verdict": "pass", "skipped": skipped}
    libraries = (
        _from_registry(request, runtime)
        if request.source == "registry"
        else _from_archives(request, runtime)
    )
    failed = any(library["verdict"] == "fail" for library in libraries)
    return report | {
        "libraries": libraries,
        "verdict": "fail" if failed else "pass",
    }
