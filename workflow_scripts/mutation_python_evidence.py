"""Reconcile mutmut's result stream with its separate per-file metadata."""

from __future__ import annotations

import fnmatch
import json
import typing as typ

if __package__:
    from .execution_evidence import ExecutionEvidence
else:
    from execution_evidence import ExecutionEvidence

if typ.TYPE_CHECKING:
    from pathlib import Path

_TERMINAL = frozenset(
    {
        "killed",
        "survived",
        "no tests",
        "skipped",
        "suspicious",
        "timeout",
        "caught by type check",
        "segfault",
    }
)


def _metadata_names(path: Path) -> tuple[str, ...]:
    """Read the discovered mutant names from one metadata record."""
    match json.loads(path.read_text(encoding="utf-8")):
        case {"exit_code_by_key": dict(records)}:
            return tuple(records)
        case _:
            msg = "invalid mutmut source metadata"
            raise ValueError(msg)


def reconcile_python(
    directory: Path, globs: list[str], outcomes: list[tuple[str, str]]
) -> ExecutionEvidence:
    """Compare selected mutants in metadata to the CLI result inventory.

    Parameters
    ----------
    directory : Path
        Working copy created by mutmut.
    globs : list[str]
        Mutant filters supplied to the tool, or empty for a full run.
    outcomes : list[tuple[str, str]]
        All parsed CLI results, possibly including other modules.

    Returns
    -------
    ExecutionEvidence
        Matching records for the selected scope.

    Raises
    ------
    ValueError
        Discovery is empty or selected outcomes are incomplete.
    """

    def selected(name: str) -> bool:
        """Apply the same module globs to discovery and result records."""
        return not globs or any(fnmatch.fnmatchcase(name, glob) for glob in globs)

    names = []
    for path in directory.rglob("*.py.meta"):
        names.extend(filter(selected, _metadata_names(path)))
    if not names:
        msg = "no selected mutants discovered in mutmut metadata"
        raise ValueError(msg)
    evidence = ExecutionEvidence(
        tuple(sorted(names)), tuple(item for item in outcomes if selected(item[0]))
    )
    evidence.validate(allowed=_TERMINAL)
    return evidence
