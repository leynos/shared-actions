"""What the check knows about packages and graphs, free of any tool's JSON."""

from __future__ import annotations

import dataclasses as dc
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

_LIBRARY_KINDS = frozenset(
    {"lib", "rlib", "dylib", "cdylib", "staticlib", "proc-macro"}
)


@dc.dataclass(frozen=True)
class Dependency:
    """One dependency a package declares.

    Attributes
    ----------
    name:
        The package depended on.
    alias:
        The name the package's features use for it.
    requirement:
        The version requirement.
    optional:
        Whether a feature has to turn it on.
    local:
        Whether it is a path dependency.
    kind:
        ``None`` for a normal dependency, else ``dev`` or ``build``.
    target:
        The platform the declaration is limited to, or ``None`` for every one.
    """

    name: str
    alias: str
    requirement: str
    optional: bool = False
    local: bool = False
    kind: str | None = None
    target: str | None = None


@dc.dataclass(frozen=True)
class Package:
    """One package.

    Attributes
    ----------
    name, version:
        Its identity.
    rust_version:
        The declared floor, if any.
    publish:
        ``None`` when unset, else the registries it may be published to.
    kinds:
        The kinds of its targets.
    features:
        Each feature with the entries it enables.
    dependencies:
        What it declares.
    consumer:
        The raw ``package.metadata.df12.consumer`` table, unvalidated.
    manifest:
        Where its manifest is.
    outside:
        Files its manifest names that may lie outside its directory.
    source:
        Where it was resolved from; ``None`` for a local package.
    identity:
        Its identifier within a graph.
    """

    name: str
    version: str
    rust_version: str | None = None
    publish: tuple[str, ...] | None = None
    kinds: frozenset[str] = frozenset()
    features: cabc.Mapping[str, tuple[str, ...]] = dc.field(default_factory=dict)
    dependencies: tuple[Dependency, ...] = ()
    consumer: object = None
    manifest: Path | None = None
    outside: tuple[str, ...] = ()
    source: str | None = None
    identity: str = ""

    @property
    def is_library(self) -> bool:
        """Whether it offers a library or procedural-macro target."""
        return bool(_LIBRARY_KINDS & self.kinds)

    @property
    def is_publishable(self) -> bool:
        """Whether it does not set ``publish = false``."""
        return self.publish != ()

    @property
    def permits_crates_io(self) -> bool:
        """Whether it may be published to crates.io."""
        return self.publish is None or "crates-io" in self.publish


@dc.dataclass(frozen=True)
class Node:
    """One resolved package's place in a graph.

    Attributes
    ----------
    features:
        The features enabled for it.
    needs:
        Identifiers it depends on outside development.
    direct:
        Identifiers of everything it depends on.
    """

    features: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()
    direct: tuple[str, ...] = ()


@dc.dataclass(frozen=True)
class Graph:
    """A resolved dependency graph.

    Attributes
    ----------
    root:
        Identifier of the package the graph was resolved for.
    packages:
        Every package by identifier.
    nodes:
        Every package's place by identifier.
    """

    root: str
    packages: cabc.Mapping[str, Package]
    nodes: cabc.Mapping[str, Node]

    @property
    def dependencies(self) -> list[Package]:
        """Every package except the root."""
        return [p for i, p in self.packages.items() if i != self.root]


@dc.dataclass(frozen=True)
class CompilerError:
    """One error the compiler reported.

    Attributes
    ----------
    package:
        Identifier of the package that failed.
    message:
        The error's text.
    """

    package: str
    message: str
