"""Choose the merge action from transport-independent readiness facts."""

from __future__ import annotations

import dataclasses
import enum
import typing as typ

type MergeStateClassification = typ.Literal["ok", "merge", "skip", "retry"]


class Rejection(enum.StrEnum):
    """Stable reason codes for branches that cannot be integrated."""

    UNMERGEABLE = "merge-state-dirty"
    OUTDATED = "merge-state-behind"
    INTEGRATED = "already-merged"


@dataclasses.dataclass(frozen=True, slots=True)
class MergeReadiness:
    """Independent facts that determine whether and how to merge."""

    conflict: bool
    rejection: Rejection | None
    ready: bool
    pending: bool


def classify_merge_state(
    facts: MergeReadiness,
) -> tuple[MergeStateClassification, str | None]:
    """Choose the action, giving conflicts priority over stale readiness.

    Parameters
    ----------
    facts : MergeReadiness
        The latest assessment of this branch.

    Returns
    -------
    tuple
        The action and the existing diagnostic code, if any.
    """
    if facts.conflict:
        return "skip", "mergeable-conflicting"
    if facts.rejection:
        return "skip", facts.rejection.value
    if facts.ready:
        return "merge", "already-mergeable"
    if facts.pending:
        return "retry", "merge-state-unknown"
    return "ok", None


@dataclasses.dataclass(frozen=True, slots=True)
class MergeStateRetryConfig:
    """Configuration for merge state refresh retry behaviour."""

    max_attempts: int
    base_sleep: float
    max_sleep: float
