"""Typed packaging metadata shared by build and package consumers."""

from __future__ import annotations

import dataclasses as dc
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path


@dc.dataclass(frozen=True, slots=True)
class PackagingConfig:
    """Static package metadata shared by packaging test consumers.

    Attributes
    ----------
    name : str
        Cargo package and package-file stem.
    bin_name : str
        Executable installed into the package.
    version : str
        Upstream package version.
    release : str
        Distribution package release number.
    """

    name: str
    bin_name: str
    version: str
    release: str


Command = tuple[str, ...]


@dc.dataclass(frozen=True, slots=True)
class PackagingProject:
    """Source and entrypoint paths shared by build and package consumers.

    Attributes
    ----------
    project_dir : Path
        Source tree used as the child working directory.
    build_script : Path
        Entrypoint that builds the project under ``target_root``.
    package_script : Path
        Entrypoint that packages the binary under ``target_root``.
    polythene_command : Command
        Executable and fixed options for isolated packaging commands.
    target_root : Path or None
        Frozen validated Cargo output root. Original project descriptions leave
        it unset; ``clone_packaging_project`` assigns it to the owned clone.
    nfpm_version_provider : Callable[[], str] or None
        Optional lazy release selection supplied by the fixture composition
        root. Omission selects the pinned release without consulting environment.
    """

    project_dir: Path
    build_script: Path
    package_script: Path
    polythene_command: Command
    target_root: Path | None = None
    nfpm_version_provider: cabc.Callable[[], str] | None = dc.field(
        default=None, kw_only=True
    )


@dc.dataclass(frozen=True, slots=True)
class BuildArtefacts:
    """Build outputs passed from the build consumer to package consumers.

    Attributes
    ----------
    target : str
        Rust target triple used to build the executable.
    man_page : Path
        Path discovered under the target root. This record does not own or
        extend the file's lifetime: callers must keep its filesystem owner and
        any enclosing source scope alive while consuming the path.
    """

    target: str
    man_page: Path


DEFAULT_TARGET: typ.Final[str] = "x86_64-unknown-linux-gnu"

DEFAULT_CONFIG: typ.Final[PackagingConfig] = PackagingConfig(
    name="rust-toy-app",
    bin_name="rust-toy-app",
    version="0.1.0",
    release="1",
)


@dc.dataclass(frozen=True, slots=True)
class PackagingRequest:
    """Package metadata and output formats for one packaging operation.

    Parameters
    ----------
    config : PackagingConfig, optional
        Metadata used by both the package child and output discovery.
    formats : tuple[str, ...], optional
        Requested formats, normalized by the package execution boundary.
    """

    config: PackagingConfig = DEFAULT_CONFIG
    formats: tuple[str, ...] = ("deb",)


DEFAULT_REQUEST: typ.Final[PackagingRequest] = PackagingRequest()

__all__ = [
    "DEFAULT_CONFIG",
    "DEFAULT_REQUEST",
    "DEFAULT_TARGET",
    "BuildArtefacts",
    "Command",
    "PackagingConfig",
    "PackagingProject",
    "PackagingRequest",
]
