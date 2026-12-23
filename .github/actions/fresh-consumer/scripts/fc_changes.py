"""Decide whether a set of changes could alter the result of the check.

Callers put no `if:` on the action, so it filters changes itself. It skips only
when it knows what changed and can rule every file out. This module only
decides; `fc_changeset` finds out what changed.
"""

from __future__ import annotations

import dataclasses as dc
import enum
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path, PurePosixPath

#: Files that change what Cargo does wherever they sit.
_ALWAYS = frozenset(
    {"Cargo.toml", "rust-toolchain", "rust-toolchain.toml", ".gitignore"}
)
_WORKFLOW_DIRECTORIES = frozenset({(".github", "workflows"), (".github", "actions")})


@dc.dataclass(frozen=True)
class Change:
    """One changed path.

    Attributes
    ----------
    status:
        Git's status letter.
    path:
        The path within the repository.
    location:
        The resolved path on disk.
    is_directory:
        Whether it is a directory, as a submodule is.
    is_lockfile:
        Whether it is the checked workspace's `Cargo.lock`.
    """

    status: str
    path: PurePosixPath
    location: Path
    is_directory: bool = False
    is_lockfile: bool = False


class Verdict(enum.Enum):
    """What a set of changes allows."""

    SKIP = "skip"
    RUN = "run"
    UNKNOWN = "unknown"


@dc.dataclass(frozen=True)
class Decision:
    """Whether to check, and why.

    Attributes
    ----------
    verdict:
        ``SKIP``; ``RUN``; or ``UNKNOWN``, which also means run.
    reason:
        Why, for the report.
    """

    verdict: Verdict
    reason: str


def reaches(change: Change, packaged: cabc.Set[Path]) -> bool:
    """Return whether one change could alter the result of the check.

    Parameters
    ----------
    change:
        The change.
    packaged:
        Every file that a release of the libraries reads.

    Returns
    -------
    bool
        Whether it cannot be ruled out.
    """
    if change.is_lockfile:
        return False
    return (
        # A deleted file is in no package list, so it cannot be ruled out.
        change.status == "D"
        or change.path.name in _ALWAYS
        or ".cargo" in change.path.parts
        or change.path.parts[:2] in _WORKFLOW_DIRECTORIES
        # A submodule is listed by its directory, not by its files.
        or change.is_directory
        or change.location in packaged
    )


def decide(
    changes: cabc.Sequence[Change] | None, packaged: cabc.Set[Path] | None
) -> Decision:
    """Decide from what is known about a pull request.

    Parameters
    ----------
    changes:
        What changed; ``None`` when that could not be found out.
    packaged:
        What the libraries package; ``None`` when that could not be listed.

    Returns
    -------
    Decision
        ``SKIP`` only when both are known and no change reaches the check.
    """
    if changes is None or packaged is None:
        return Decision(Verdict.UNKNOWN, "the changes or package files are unknown")
    if any(reaches(change, packaged) for change in changes):
        return Decision(Verdict.RUN, "a change could reach a consumer")
    return Decision(
        Verdict.SKIP,
        f"none of the {len(changes)} changed files is a manifest, toolchain, "
        "Cargo or ignore setting, workflow, or part of a library's package",
    )
