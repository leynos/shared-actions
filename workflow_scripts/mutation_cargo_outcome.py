"""Decide cargo-mutants outcomes from explicit execution and inventory values.

The inventory companion acquires observations and the reporting companion
renders events. This module classifies
its immutable ``MutationResult`` without reading files or emitting annotations.
The runner re-exports the existing exit and empty-run helpers for Python callers.
"""

from __future__ import annotations

import dataclasses

#: cargo-mutants exit codes that are informative outcomes, not failures.
INFORMATIVE_EXIT_CODES: frozenset[int] = frozenset({0, 2, 3})

EXIT_CODE_MEANINGS = {
    0: "all mutants caught",
    1: "usage error",
    2: "missed mutants",
    3: "test timeouts",
    4: "baseline tests failing",
    70: "internal error",
}


#: Reported when the run enumerated nothing. Distinct from "all mutants
#: caught", which is what an empty run used to be recorded as.
NO_MUTANTS = "no mutants found"


@dataclasses.dataclass(frozen=True, slots=True)
class MutationResult:
    """Observed mutation execution facts used by the pure outcome decision.

    Attributes
    ----------
    code : int
        Cargo-mutants exit status.
    enumerated : int | None
        Inventory count for status zero, or ``None`` for unknown or unread data.
    sharded : bool
        Whether the invocation was one shard of several.

    Examples
    --------
    ``MutationResult(code=0, enumerated=0, sharded=False)`` describes an empty
    unsharded run, which requires an explicit allowance to succeed.
    """

    code: int
    enumerated: int | None
    sharded: bool


def interpret_exit_code(code: int) -> tuple[bool, str]:
    """Classify a cargo-mutants exit code under the workflow contract.

    Parameters
    ----------
    code : int
        The tool's exit code.

    Returns
    -------
    tuple[bool, str]
        ``(is_success, human_readable_meaning)``.
    """
    meaning = EXIT_CODE_MEANINGS.get(code, "unexpected exit code")
    return code in INFORMATIVE_EXIT_CODES, meaning


def classify_empty_run(
    *,
    meaning: str,
    enumerated: int | None,
    sharded: bool,
    allowed: bool,
) -> tuple[bool, str]:
    """Separate a clean pass from an empty one.

    cargo-mutants exits ``0`` for both, so the exit code alone cannot tell
    a lane that caught every mutant from a lane whose filters matched
    nothing.

    Parameters
    ----------
    meaning : str
        The meaning the exit code alone gives, used when the run was not
        empty or cannot be shown to be.
    enumerated : int | None
        Mutants enumerated, or ``None`` when the inventory is unreadable.
    sharded : bool
        Whether the run was one shard of several.
    allowed : bool
        Whether the caller opted in to an empty run.

    Returns
    -------
    tuple[bool, str]
        ``(is_success, human_readable_meaning)``.
    """
    if enumerated is None or enumerated > 0:
        return True, meaning
    if sharded:
        # Sharding splits the inventory after enumeration, so an empty
        # shard is ordinary when there are fewer mutants than shards.
        return True, f"{NO_MUTANTS} in this shard"
    if allowed:
        return True, f"{NO_MUTANTS} (allowed)"
    return False, NO_MUTANTS


def decide_outcome(
    result: MutationResult, *, allow_no_mutants: bool
) -> tuple[bool, str]:
    """Classify explicit facts without acquiring inventory or reporting events.

    Parameters
    ----------
    result : MutationResult
        Completed execution and inventory observations.
    allow_no_mutants : bool
        Whether an empty unsharded run is expected.

    Returns
    -------
    tuple[bool, str]
        Success and the existing human-readable outcome.

    Examples
    --------
    ``decide_outcome(MutationResult(0, 0, False), allow_no_mutants=False)``
    returns ``(False, "no mutants found")``.
    """
    require_allowance(allow_no_mutants)
    success, meaning = interpret_exit_code(result.code)
    if result.code == 0:
        return classify_empty_run(
            meaning=meaning,
            enumerated=result.enumerated,
            sharded=result.sharded,
            allowed=allow_no_mutants,
        )
    return success, meaning


def require_allowance(value: object) -> None:
    """Require a Boolean empty-run allowance at a Python API boundary.

    Parameters
    ----------
    value : object
        The supplied allowance, checked before execution or decision-making.

    Raises
    ------
    TypeError
        If the value is not a Boolean.

    Examples
    --------
    ``require_allowance(False)`` succeeds; ``require_allowance("false")`` raises
    ``TypeError`` instead of interpreting the nonempty string as true.
    """
    if not isinstance(value, bool):
        message = "allow_no_mutants must be a bool"
        raise TypeError(message)
