"""Allow a coverage lane to be skipped on a pull request that changes no code.

A pull-request coverage lane must be impossible to skip, with one narrow
exception: the config-only classifier of ``leynos/shared-actions``
(``config-only-changes``) may gate the lane's job, because a pull request
that changes only files no CI job reads cannot move the ratchet, which reads
main's baseline. The exception is deliberately small:

- the job's condition is exactly ``!cancelled() &&
  needs.changes.outputs.config-only != 'true'``, compared as normalised text,
  so a failed classifier still runs the lane;
- a shim job runs in the opposite case, on exactly
  ``!cancelled() && needs.changes.outputs.config-only == 'true'``, and
  publishes the same check names, so no required context is stranded.

Any other condition, or a missing or drifting shim, leaves the clause failing.
"""

from __future__ import annotations

import re
import typing as typ

from .expressions import ConditionError, conjuncts
from .reading import jobs

if typ.TYPE_CHECKING:
    from .loading import Document

#: The conjuncts a gated lane job may carry besides nothing else.
LANE_GATE: typ.Final[frozenset[str]] = frozenset(
    {"!cancelled()", "needs.changes.outputs.config-only != 'true'"}
)
#: The conjuncts of the shim job that runs in the opposite case.
SHIM_GATE: typ.Final[frozenset[str]] = frozenset(
    {"!cancelled()", "needs.changes.outputs.config-only == 'true'"}
)

_MATRIX_REFERENCE: typ.Final[re.Pattern[str]] = re.compile(
    r"\$\{\{\s*matrix\.(?P<key>[A-Za-z0-9_-]+)\s*\}\}"
)


def _terms(condition: object) -> frozenset[str] | None:
    """Return a condition's conjuncts, or ``None`` when it cannot be read."""
    try:
        return frozenset(conjuncts(condition))
    except ConditionError:
        return None


def _rows(job: dict[str, object]) -> list[dict[str, object]]:
    """Return a job's matrix include rows, or one empty row without a matrix."""
    strategy = job.get("strategy")
    matrix = strategy.get("matrix") if isinstance(strategy, dict) else None
    include = matrix.get("include") if isinstance(matrix, dict) else None
    rows = (
        [row for row in include if isinstance(row, dict)]
        if isinstance(include, list)
        else []
    )
    return rows or [{}]


def _check_names(job_id: str, job: dict[str, object]) -> list[str]:
    """Return the sorted check names a job publishes, one per matrix row."""
    template = str(job.get("name", job_id))

    def render(row: dict[str, object]) -> str:
        """Substitute the row's values into the name template."""
        return _MATRIX_REFERENCE.sub(
            lambda match: str(row.get(match["key"], match.group(0))), template
        )

    return sorted(render(row) for row in _rows(job))


def lane_is_gated_with_a_shim(document: Document, lane: dict[str, object]) -> bool:
    """Return whether a lane job carries the config-only gate and has its shim.

    Parameters
    ----------
    document : Document
        The workflow holding the lane.
    lane : dict[str, object]
        The lane's job mapping.

    Returns
    -------
    bool
        ``True`` only when the job's whole condition is the lane gate and
        another job in the workflow runs on the shim gate under exactly the
        same check names.
    """
    if _terms(lane.get("if")) != LANE_GATE:
        return False
    every = jobs(document)
    lane_id = next((key for key, job in every.items() if job is lane), None)
    if lane_id is None:
        return False
    wanted = _check_names(lane_id, lane)
    return any(
        _terms(job.get("if")) == SHIM_GATE and _check_names(key, job) == wanted
        for key, job in every.items()
        if job is not lane
    )
