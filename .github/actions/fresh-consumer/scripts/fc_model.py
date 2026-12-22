"""Shared values for the fresh-consumer check."""

from __future__ import annotations

import dataclasses as dc
import typing as typ

#: The Cargo that packages a workspace and fetches published releases. It is
#: fixed by the action so a caller cannot choose how archives are built.
PACKAGING_TOOLCHAIN = "1.100.1"

#: The first Cargo that honours `resolver.incompatible-rust-versions`.
FIRST_AWARE_CARGO = (1, 84, 0)

#: The first Cargo that reads edition 2021 and edition 2024 manifests.
FIRST_EDITION_2021 = (1, 56, 0)
FIRST_EDITION_2024 = (1, 85, 0)

#: Package sources a consumer may resolve from, besides the candidate archives.
CRATES_IO_SOURCES = (
    "registry+https://github.com/rust-lang/crates.io-index",
    "sparse+https://index.crates.io/",
)

#: A JSON object, as an adapter reads it before making records of it.
Json = dict[str, typ.Any]


class FreshConsumerError(Exception):
    """A condition the job reports by name instead of failing obscurely."""


@dc.dataclass(frozen=True)
class Selection:
    """One feature selection a consumer is built with.

    Attributes
    ----------
    name:
        The selection's name in the report.
    features:
        Library features to enable.
    default_features:
        Whether the library's default features are on.
    canary:
        Path of the canary source inside the packaged crate.
    run:
        Whether the built canary is run.
    """

    name: str
    features: tuple[str, ...]
    default_features: bool
    canary: str
    run: bool


def version_tuple(version: str) -> tuple[int, int, int]:
    """Return a `rust-version` such as `1.94` as a comparable triple.

    Parameters
    ----------
    version:
        A version of one to three numeric parts, with optional suffix.

    Returns
    -------
    tuple[int, int, int]
        Major, minor and patch, with missing parts as zero.

    Raises
    ------
    FreshConsumerError
        If a part is not a number.

    Examples
    --------
    >>> version_tuple("1.94")
    (1, 94, 0)
    """
    core = version.split("-", 1)[0].split("+", 1)[0]
    parts = [*core.split("."), "0", "0"][:3]
    try:
        major, minor, patch = (int(part) for part in parts)
    except ValueError:
        message = f"rust-version {version!r} is not a version number"
        raise FreshConsumerError(message) from None
    return major, minor, patch


def exact_toolchain(version: str) -> str:
    """Return the exact release a declared `rust-version` names.

    Parameters
    ----------
    version:
        The declared `rust-version`.

    Returns
    -------
    str
        The same version with all three parts.

    Raises
    ------
    FreshConsumerError
        If a part is not a number.

    Examples
    --------
    >>> exact_toolchain("1.94")
    '1.94.0'
    """
    return ".".join(str(part) for part in version_tuple(version))
