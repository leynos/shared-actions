"""Write the consumer workspace that a library is built from."""

from __future__ import annotations

import dataclasses as dc
import json
import typing as typ

from fc_model import FIRST_EDITION_2024, FreshConsumerError, version_tuple

if typ.TYPE_CHECKING:
    from pathlib import Path

    from fc_declaration import Declaration
    from fc_model import Json, Selection

# Cargo 1.100 silences the compiler's unused-dependency lint and reports it
# through its own, which a manifest has to deny.
_MANIFEST_LINT = ("", "[lints.cargo]", 'unused_dependencies = "deny"')


@dc.dataclass(frozen=True)
class Subject:
    """The package under check and where its substitutes come from."""

    name: str
    version: str
    floor: str
    root: Path
    declaration: Declaration
    release: typ.Mapping[str, str] = dc.field(default_factory=dict)
    siblings: tuple[tuple[str, str], ...] = ()
    repository: str = ""


@dc.dataclass(frozen=True)
class Mode:
    """How a consumer workspace resolves."""

    resolver: str
    policy: str


#: What the verdict rests on: a new resolver-2 workspace.
AS_CONSUMER = Mode("2", "allow")
#: The comparison: a resolution that respects `rust-version`.
CONTROL = Mode("3", "fallback")


def _candidate_requirements(
    names: tuple[str, ...], release: typ.Mapping[str, str]
) -> tuple[tuple[str, str], ...]:
    """Require the exact candidate of each sibling."""
    missing = sorted(set(names) - set(release))
    if missing:
        message = f"sibling not among the packages: {', '.join(missing)}"
        raise FreshConsumerError(message)
    return tuple((name, f"={release[name]}") for name in names)


def _published_requirements(
    package: Json, names: tuple[str, ...]
) -> tuple[tuple[str, str], ...]:
    """Require what the published library does, else the version beside it."""
    required = {d["name"]: d["req"] for d in package["dependencies"] if not d["kind"]}
    return tuple((name, required.get(name, f"={package['version']}")) for name in names)


def sibling_requirements(
    package: Json,
    names: tuple[str, ...],
    release: typ.Mapping[str, str],
) -> tuple[tuple[str, str], ...]:
    """Return the requirement the consumer places on each declared sibling.

    Parameters
    ----------
    package:
        The library under check, as `cargo metadata` describes it.
    names:
        The declared siblings.
    release:
        Candidate versions by name; empty for a published release.
    """
    if release:
        return _candidate_requirements(names, release)
    return _published_requirements(package, names)


def _package_lines(subject: Subject, mode: Mode) -> list[str]:
    """Return the consumer's own package and target."""
    edition = "2024" if version_tuple(subject.floor) >= FIRST_EDITION_2024 else "2021"
    return [
        "[package]",
        'name = "fresh-consumer-canary"',
        'version = "0.0.0"',
        f'edition = "{edition}"',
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


def _canary(subject: Subject, selection: Selection) -> str:
    """Return the canary source, read from inside the packaged crate."""
    root = subject.root.resolve()
    path = (root / selection.canary).resolve()
    inside = path.is_relative_to(root)
    if inside and path.is_file():
        return path.read_text(encoding="utf-8")
    message = (
        f"{subject.name}: canary {selection.canary!r} is not a file in the "
        "packaged crate; add it to `package.include`"
    )
    raise FreshConsumerError(message)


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
    """Create a consumer workspace with no lockfile."""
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
        _canary(subject, selection), encoding="utf-8"
    )
