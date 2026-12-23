"""Check every library that a source offers, and assemble the report."""

from __future__ import annotations

import dataclasses as dc
import tempfile
import typing as typ
from pathlib import Path

from fc_archives import read_canaries
from fc_changes import Verdict
from fc_changeset import fetch_base, pull_request_decision
from fc_consumer import Cargos, Cell, check_selection, needs_newer_control
from fc_declaration import parse_declaration
from fc_manifest import Subject, sibling_requirements
from fc_model import PACKAGING_TOOLCHAIN, FreshConsumerError, exact_toolchain
from fc_sources import (
    Release,
    fetch_published,
    package_and_commit_candidates,
    registry_specs,
)
from fc_toolchain import Cargo, Git, install_toolchain

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from fc_declaration import Declaration
    from fc_model import Json
    from fc_sources import Offer
    from fc_toolchain import Toolchain

SOURCES = ("workspace", "candidate", "registry")


@dc.dataclass(frozen=True)
class Request:
    """What to check. Every field locates something; none weakens the check.

    Attributes
    ----------
    source:
        ``workspace``, ``candidate`` or ``registry``.
    manifest:
        The workspace manifest.
    candidate_directory:
        Where the `.crate` files are, for ``candidate``.
    packages:
        ``name`` or ``name@version`` entries, for ``registry``.
    base:
        The pull request's base commit, empty when unknown; ``None`` when this
        is not a pull request.
    """

    source: str
    manifest: Path
    candidate_directory: Path | None = None
    packages: tuple[str, ...] = ()
    base: str | None = None


@dc.dataclass(frozen=True)
class Runtime:
    """The scratch directory and tools a check runs with.

    Attributes
    ----------
    work:
        The scratch directory.
    toolchain:
        Installs a release and returns it.
    packaging:
        The release that packages and fetches.
    test_config:
        Configuration for the isolated `CARGO_HOME`. Only the tests set it, to
        stand a synthetic registry in for crates.io; no action input reaches it.
    git:
        The Git that reads the checkout.
    """

    work: Path
    toolchain: cabc.Callable[[str], Toolchain] = install_toolchain
    packaging: str = PACKAGING_TOOLCHAIN
    test_config: str = ""
    git: Git = dc.field(default_factory=Git)

    @property
    def cargo_home(self) -> Path:
        """The `CARGO_HOME` that this check's Cargos share."""
        return self.work / "cargo-home"

    def prepare_cargo_home(self) -> None:
        """Create the isolated `CARGO_HOME` and write its configuration.

        Call it before using a Cargo that `cargo` returns.
        """
        self.cargo_home.mkdir(parents=True, exist_ok=True)
        if self.test_config:
            (self.cargo_home / "config.toml").write_text(
                self.test_config, encoding="utf-8"
            )

    def install(self, version: str) -> Toolchain:
        """Install a release if it is absent, and return it.

        Parameters
        ----------
        version:
            The exact release.

        Returns
        -------
        Toolchain
            The installed release.

        Raises
        ------
        FreshConsumerError
            If it cannot be installed.
        """
        return self.toolchain(version)

    def cargo(self, toolchain: Toolchain) -> Cargo:
        """Return an installed release's Cargo with this check's isolated home.

        Parameters
        ----------
        toolchain:
            A release that `install` returned.

        Returns
        -------
        Cargo
            That Cargo.
        """
        return Cargo(toolchain, self.cargo_home)


def _cargos(runtime: Runtime, floor: str) -> Cargos:
    """Return the Cargos that check a library with this floor."""
    floor_cargo = runtime.cargo(runtime.install(exact_toolchain(floor)))
    if needs_newer_control(floor):
        packaging = runtime.cargo(runtime.install(runtime.packaging))
        return Cargos(floor_cargo, packaging)
    return Cargos(floor_cargo, floor_cargo)


def _run_selections(
    runtime: Runtime, offer: Offer, release: Release, declaration: Declaration
) -> list[Json]:
    """Check each declared selection of a library that has a floor."""
    package = offer.package
    subject = Subject(
        name=package.name,
        version=package.version,
        floor=typ.cast("str", package.rust_version),
        declaration=declaration,
        canaries=read_canaries(
            package.name, offer.root, (s.canary for s in declaration.selections)
        ),
        release=release.versions,
        siblings=sibling_requirements(package, declaration.siblings, release.versions),
        repository=release.repository,
    )
    cargos = _cargos(runtime, subject.floor)
    cells = runtime.work / "cells"
    cells.mkdir(exist_ok=True)
    return [
        check_selection(
            cargos,
            # A new directory each time: one library can be offered twice.
            Path(tempfile.mkdtemp(prefix=f"{subject.name}-", dir=cells)),
            Cell(subject, selection),
        )
        for selection in declaration.selections
    ]


def _declared(declaration: Declaration) -> Json:
    """State what a declaration leaves unchecked."""
    return {
        "no_default_features": any(
            s.name == "no-default-features" for s in declaration.selections
        ),
        "exclusions": [
            {"feature": feature, "reason": reason}
            for feature, reason in declaration.exclusions
        ],
    }


def _check_library(runtime: Runtime, offer: Offer, release: Release) -> Json:
    """Check one library's declared selections."""
    package = offer.package
    result: Json = {
        "name": package.name,
        "version": package.version,
        "rust_version": package.rust_version,
        "sha256": offer.sha256,
        "selections": [],
        "exclusions": [],
    }
    declaration = parse_declaration(package)
    if declaration is None:
        return result | {
            "verdict": "fail" if release.releasing else "warning",
            "message": "declares no package.metadata.df12.consumer table",
        }
    result |= _declared(declaration)
    if not package.rust_version:
        return result | {
            "verdict": "fail",
            "message": "declares no rust-version, so there is no floor to check",
        }
    selections = _run_selections(runtime, offer, release, declaration)
    passed = all(s["verdict"] == "pass" for s in selections)
    return result | {"selections": selections, "verdict": "pass" if passed else "fail"}


def _guarded(check_one: cabc.Callable[[], Json], name: str) -> Json:
    """Report one library's named error without losing the others' results."""
    try:
        return check_one()
    except FreshConsumerError as error:
        return {
            "name": name,
            "verdict": "fail",
            "message": str(error),
            "selections": [],
        }


def _check_archives(request: Request, runtime: Runtime) -> Json:
    """Check libraries from packaged archives, substituting the release set.

    Every archive is listed, so that admission can refuse one the report never
    saw, whether or not it holds a library.
    """
    offers, release = package_and_commit_candidates(request, runtime)
    libraries = [
        _guarded(
            lambda o=offer: _check_library(runtime, o, release),
            offer.package.name,
        )
        for offer in offers
    ]
    return {"libraries": libraries, "archives": list(release.archives)}


def _check_published(runtime: Runtime, spec: str, index: int) -> Json:
    """Fetch and check one published library."""
    offer = fetch_published(runtime, spec, index)
    package = offer.package
    if package.rust_version:
        return _check_library(runtime, offer, Release())
    return {
        "name": package.name,
        "version": package.version,
        "rust_version": None,
        "verdict": "fail",
        "message": "the published release declares no rust-version",
        "selections": [],
    }


def _check_registry(request: Request, runtime: Runtime) -> Json:
    """Check published releases, with no substitution."""
    specs, elsewhere = registry_specs(request, runtime)
    libraries = elsewhere + [
        _guarded(lambda s=spec, i=index: _check_published(runtime, s, i), spec)
        for index, spec in enumerate(specs)
    ]
    return {"libraries": libraries}


def _skip_reason(request: Request, runtime: Runtime) -> str | None:
    """Return why a pull request's checkout needs no check.

    A release or a scheduled run always checks.
    """
    if request.source != "workspace" or request.base is None:
        return None
    cargo = runtime.cargo(runtime.install(runtime.packaging))
    decision = pull_request_decision(cargo, runtime.git, request.manifest, request.base)
    return decision.reason if decision.verdict is Verdict.SKIP else None


def check(request: Request, runtime: Runtime) -> Json:
    """Check every library the request's source offers.

    Parameters
    ----------
    request:
        Where the packages come from.
    runtime:
        The scratch directory and tools.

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
    runtime.prepare_cargo_home()
    if request.source == "workspace" and request.base:
        fetch_base(runtime.git, request.manifest.parent, request.base)
    report: Json = {"schema_version": 1, "source": request.source}
    if skipped := _skip_reason(request, runtime):
        return report | {"libraries": [], "verdict": "pass", "skipped": skipped}
    gather = _check_registry if request.source == "registry" else _check_archives
    checked = gather(request, runtime)
    failed = any(library["verdict"] == "fail" for library in checked["libraries"])
    return report | checked | {"verdict": "fail" if failed else "pass"}
