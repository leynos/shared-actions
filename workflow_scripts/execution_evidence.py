"""Reconcile independently requested work and observed outcomes."""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@dataclasses.dataclass(frozen=True, slots=True)
class ExecutionEvidence:
    """Describe a single lane's observed work independently of its exit code.

    Attributes
    ----------
    expected_ids : tuple[str, ...]
        Identifiers from the tool's separate discovery inventory.
    outcomes : tuple[tuple[str, str], ...]
        Identifiers paired with their terminal states, retaining duplicates.
    """

    expected_ids: tuple[str, ...]
    outcomes: tuple[tuple[str, str], ...]

    def validate(self, *, allowed: cabc.Set[str]) -> None:
        """Check exact coverage before a caller interprets any outcomes.

        Parameters
        ----------
        allowed : collections.abc.Set[str]
            Terminal states supported by the selected tool's adapter.

        Raises
        ------
        ValueError
            For duplicate, empty, unrequested, missing or unrecognised records.
        """
        expected = set(self.expected_ids)
        actual = dict(self.outcomes)
        sizes = len(self.expected_ids), len(self.outcomes)
        if (len(expected), len(actual)) != sizes:
            msg = "duplicate inventory or outcome identifier"
            raise ValueError(msg)
        if not all(map(str.strip, expected)) or expected != actual.keys():
            msg = "outcomes do not match the discovered inventory"
            raise ValueError(msg)
        if not set(actual.values()) <= allowed:
            msg = "unrecognised execution outcome"
            raise ValueError(msg)
