"""Write the consumer workspace that a library is built from."""

from __future__ import annotations

import dataclasses as dc
import json
import typing as typ

from fc_model import (
    FIRST_EDITION_2021,
    FIRST_EDITION_2024,
    FreshConsumerError,
    version_tuple,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from fc_declaration import Declaration
    from fc_model import Selection
    from fc_records import Package

# Cargo 1.100 silences the compiler's unused-dependency lint and reports it
# through its own, which a manifest has to deny.
_MANIFEST_LINT = ("", "[lints.cargo]", 'unused_dependencies = "deny"')


@dc.dataclass(frozen=True)
class Subject:
    """The package under check and where its substitutes come from.

    Attributes
    ----------
    name, version:
        Its identity.
    floor:
        Its `rust-version`.
    declaration:
        The check it declares.
    canaries:
        Canary sources by their path in the package.
    release:
        Candidate versions by name; empty for a published release.
    siblings:
        Requirements the consumer places on sibling packages.
    repository:
        URL of the candidate repository.
    """

    name: str
    version: str
    floor: str
    declaration: Declaration
    canaries: cabc.Mapping[str, str]
    release: cabc.Mapping[str, str] = dc.field(default_factory=dict)
    siblings: tuple[tuple[str, str], ...] = ()
    repository: str = ""


@dc.dataclass(frozen=True)
class Mode:
    """How a consumer workspace resolves.

    Attributes
    ----------
    resolver:
        The resolver version.
    policy:
        `resolver.incompatible-rust-versions`.
    """

    resolver: str
    policy: str


#: What the verdict rests on: a new resolver-2 workspace.
AS_CONSUMER = Mode("2", "allow")
#: The comparison: a resolution that respects `rust-version`.
CONTROL = Mode("3", "fallback")


def _candidate_requirements(
    names: tuple[str, ...], release: cabc.Mapping[str, str]
) -> tuple[tuple[str, str], ...]:
    """Require the exact candidate of each sibling."""
    missing = sorted(set(names) - set(release))
    if missing:
        message = f"sibling not among the packages: {', '.join(missing)}"
        raise FreshConsumerError(message)
    return tuple((name, f"={release[name]}") for name in names)


def _published_requirements(
    package: Package, names: tuple[str, ...]
) -> tuple[tuple[str, str], ...]:
    """Require what the published library does, else the version beside it."""
    required = {d.name: d.requirement for d in package.dependencies if not d.kind}
    return tuple((name, required.get(name, f"={package.version}")) for name in names)


def sibling_requirements(
    package: Package,
    names: tuple[str, ...],
    release: cabc.Mapping[str, str],
) -> tuple[tuple[str, str], ...]:
    """Return the requirement the consumer places on each declared sibling.

    Parameters
    ----------
    package:
        The library under check.
    names:
        The declared siblings.
    release:
        Candidate versions by name; empty for a published release.

    Returns
    -------
    tuple[tuple[str, str], ...]
        Name and requirement pairs.

    Raises
    ------
    FreshConsumerError
        If a sibling is not among the candidates.
    """
    if release:
        return _candidate_requirements(names, release)
    return _published_requirements(package, names)


def _edition(floor: str) -> str:
    """Return the newest edition that the floor's Cargo reads."""
    triple = version_tuple(floor)
    if triple >= FIRST_EDITION_2024:
        return "2024"
    return "2021" if triple >= FIRST_EDITION_2021 else "2018"


def _package_lines(subject: Subject, mode: Mode) -> list[str]:
    """Return the consumer's own package and target."""
    return [
        "[package]",
        'name = "fresh-consumer-canary"',
        'version = "0.0.0"',
        f'edition = "{_edition(subject.floor)}"',
        f'rust-version = "{subject.floor}"',
        f'resolver = "{mode.resolver}"',
        "publish = false",
        "",
        "[workspace]",
        "",
        "[[bin]]",
        'name = "canary"',
        'path = "src/main.rs"',
    ]


def _library_line(subject: Subject, selection: Selection) -> str:
    """Return the requirement on the library under check."""
    features = ", ".join(json.dumps(f) for f in selection.features)
    return (
        f'{subject.name} = {{ version = "={subject.version}", '
        f"default-features = {str(selection.default_features).lower()}, "
        f"features = [{features}] }}"
    )


def _canary_dependency_lines(subject: Subject) -> list[str]:
    """Return the canary's own crates.io dependencies."""
    declared = subject.declaration.dependencies
    reserved = {subject.name, *subject.release}
    clashes = sorted(reserved.intersection(name for name, _ in declared))
    if clashes:
        message = f"canary dependency {clashes[0]} is part of the release set"
        raise FreshConsumerError(message)
    return [f"{name} = {value}" for name, value in declared]


def _patch_lines(subject: Subject) -> list[str]:
    """Return the substitution of the release set, when there is one."""
    if not subject.release:
        return []
    return [
        "",
        "[patch.crates-io]",
        *(
            f'{name} = {{ git = "{subject.repository}" }}'
            for name in sorted(subject.release)
        ),
    ]


def _manifest(subject: Subject, selection: Selection, mode: Mode) -> str:
    """Return the consumer workspace's manifest."""
    lines = [
        *_package_lines(subject, mode),
        "",
        "[dependencies]",
        _library_line(subject, selection),
        *(f"{name} = {json.dumps(req)}" for name, req in subject.siblings),
        *_canary_dependency_lines(subject),
        *_patch_lines(subject),
        *_MANIFEST_LINT,
    ]
    return "\n".join(lines) + "\n"


def _refuse_outer_configuration(directory: Path) -> None:
    """Refuse a directory that Cargo configuration above it would reach."""
    configured = [
        parent
        for parent in directory.resolve().parents
        for name in ("config", "config.toml")
        if (parent / ".cargo" / name).exists()
    ]
    if configured:
        message = f"Cargo configuration in {configured[0]} would reach the consumer"
        raise FreshConsumerError(message)


def write_consumer(
    directory: Path, subject: Subject, selection: Selection, mode: Mode
) -> None:
    """Create a consumer workspace with no lockfile.

    Parameters
    ----------
    directory:
        Where to create it.
    subject:
        The package under check.
    selection:
        The features to build.
    mode:
        How it resolves.

    Raises
    ------
    FreshConsumerError
        If outer Cargo configuration would reach it, or a canary dependency
        belongs to the release set.
    """
    _refuse_outer_configuration(directory)
    (directory / "src").mkdir(parents=True)
    (directory / ".cargo").mkdir()
    (directory / "Cargo.toml").write_text(
        _manifest(subject, selection, mode), encoding="utf-8"
    )
    (directory / ".cargo" / "config.toml").write_text(
        f'[resolver]\nincompatible-rust-versions = "{mode.policy}"\n',
        encoding="utf-8",
    )
    (directory / "src" / "main.rs").write_text(
        subject.canaries[selection.canary], encoding="utf-8"
    )
