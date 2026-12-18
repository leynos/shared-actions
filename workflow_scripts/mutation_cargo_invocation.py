"""Define mutation target values and their input invariants.

``MutantsInvocation`` retains explicit tuples and validates shard bounds through
``InvalidShardCountError`` and ``InvalidShardIndexError``. Construction reads no
environment or files and imports only the standard library.

``mutation_cargo_cli`` translates external workflow inputs into these values.
``mutation_cargo_command`` re-exports them for existing Python callers and
encodes a validated target as Cargo arguments at the command adapter boundary.
"""

from __future__ import annotations

import dataclasses


class InvalidShardCountError(ValueError):
    """Reject a nonpositive shard count.

    Parameters
    ----------
    shard_count : int
        Invalid number of shards supplied by the caller.
    """

    def __init__(self, shard_count: int) -> None:
        """Retain the count so adapters can report their external terminology."""
        self.shard_count = shard_count
        super().__init__(f"shard count must be at least 1, got {shard_count}")


class InvalidShardIndexError(ValueError):
    """Reject an index outside the target's shard range.

    Parameters
    ----------
    shard : int
        Invalid zero-based shard index.
    shard_count : int
        Number of shards bounding the valid index range.
    """

    def __init__(self, shard: int, shard_count: int) -> None:
        """Retain the bounds for adapters without coupling their diagnostics."""
        self.shard = shard
        self.shard_count = shard_count
        super().__init__(f"shard index must be in [0, {shard_count}), got {shard}")


def _require_arguments(name: str, values: object) -> None:
    """Reject encoded strings and mutable or non-string argument collections."""
    if not isinstance(values, tuple) or not all(isinstance(v, str) for v in values):
        message = f"{name} must be a tuple of strings"
        raise TypeError(message)


@dataclasses.dataclass(frozen=True, slots=True)
class MutantsInvocation:
    """Configuration for one mutation-testing matrix target.

    Attributes
    ----------
    files : tuple[str, ...]
        Individual file paths relative to ``target_dir``.
    shard : int
        Zero-based shard index.
    shard_count : int
        Positive number of shards in the target matrix.
    timeout_multiplier : str
        Per-mutant timeout multiplier.
    exclude_globs : tuple[str, ...]
        Individual exclusion globs, already normalized by the caller.
    extra_args : tuple[str, ...]
        Individual arguments appended verbatim without shell parsing.
    target_dir : str
        Directory of the mutation target.

    Raises
    ------
    InvalidShardCountError
        If ``shard_count`` is below 1.
    InvalidShardIndexError
        If ``shard`` falls outside ``0 <= shard < shard_count``.
    TypeError
        If any argument collection is not a tuple of strings.

    Examples
    --------
    ``MutantsInvocation(shard=1, shard_count=2)`` selects the second shard.
    ``MutantsInvocation(shard=2, shard_count=2)`` raises ``ValueError``.
    """

    files: tuple[str, ...] = ()
    shard: int = 0
    shard_count: int = 1
    timeout_multiplier: str = "3"
    exclude_globs: tuple[str, ...] = ()
    extra_args: tuple[str, ...] = ()
    target_dir: str = "."

    def __post_init__(self) -> None:
        """Reject shard settings that cannot identify a valid matrix target."""
        _require_arguments("files", self.files)
        _require_arguments("exclude_globs", self.exclude_globs)
        _require_arguments("extra_args", self.extra_args)
        if self.shard_count < 1:
            raise InvalidShardCountError(self.shard_count)
        if not 0 <= self.shard < self.shard_count:
            raise InvalidShardIndexError(self.shard, self.shard_count)
