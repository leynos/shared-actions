"""Allow a coverage lane to be skipped on a pull request that changes no code.

A pull-request coverage lane must be impossible to skip, with one narrow
exception: the config-only classifier of ``leynos/shared-actions``
(``config-only-changes``) may gate the lane's job, because a pull request
that changes only files no CI job reads cannot move the ratchet, which reads
main's baseline. The exception is deliberately small:

- the job's condition is exactly ``!cancelled() &&
  needs.changes.outputs.config-only != 'true'``, compared as normalised text,
  so a failed classifier still runs the lane;
- a shim job that needs ``changes`` runs in the opposite case, on exactly
  ``!cancelled() && needs.changes.outputs.config-only == 'true'``, and
  publishes the same check names with every matrix cell expanded, so no
  required context is stranded;
- the ``changes`` job's ``config-only`` output is the output of a step that
  runs the ``config-only-changes`` action.

Any other condition, a missing or drifting shim, a name that cannot be
resolved, or an output not wired to the classifier leaves the clause failing.
"""

from __future__ import annotations

import itertools
import re
import typing as typ

from .expressions import ConditionError, conjuncts
from .reading import jobs, steps

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .loading import Document

#: The conjuncts a gated lane job may carry besides nothing else.
LANE_GATE: typ.Final[frozenset[str]] = frozenset(
    {"!cancelled()", "needs.changes.outputs.config-only != 'true'"}
)
#: The conjuncts of the shim job that runs in the opposite case.
SHIM_GATE: typ.Final[frozenset[str]] = frozenset(
    {"!cancelled()", "needs.changes.outputs.config-only == 'true'"}
)

#: Where the approved classifier may be called from.
REMOTE_CLASSIFIER: typ.Final[str] = (
    "leynos/shared-actions/.github/actions/config-only-changes@"
)
LOCAL_CLASSIFIER: typ.Final[str] = "./.github/actions/config-only-changes"
_OUTPUT_REFERENCE: typ.Final[re.Pattern[str]] = re.compile(
    r"^\$\{\{\s*steps\.(?P<step>[A-Za-z0-9_-]+)\.outputs\.config-only\s*\}\}$"
)
_MATRIX_REFERENCE: typ.Final[re.Pattern[str]] = re.compile(
    r"\$\{\{\s*matrix(?:\.(?P<dot>[A-Za-z0-9_-]+)"
    r"|\[\s*(?P<quote>['\"])(?P<index>[^'\"]+)(?P=quote)\s*\])\s*\}\}"
)


def _terms(condition: object) -> frozenset[str] | None:
    """Return a condition's conjuncts, or ``None`` when it cannot be read."""
    try:
        return frozenset(conjuncts(condition))
    except ConditionError:
        return None


def _dict_rows(value: object) -> list[dict[str, object]] | None:
    """Return a matrix list of mappings, empty when absent, ``None`` if malformed."""
    if value is None:
        return []
    if isinstance(value, list) and all(isinstance(row, dict) for row in value):
        return typ.cast("list[dict[str, object]]", value)
    return None


def _matches(
    cell: dict[str, object], row: dict[str, object], keys: cabc.Container[str]
) -> bool:
    """Return whether a cell agrees with a row on every key in ``keys``."""
    return all(cell.get(k) == v for k, v in row.items() if k in keys)


def _product(axes: dict[str, list[object]]) -> list[dict[str, object]]:
    """Return the cells of the axes' cross product, none when there are no axes."""
    if not axes:
        return []
    return [
        dict(zip(axes, combo, strict=True))
        for combo in itertools.product(*axes.values())
    ]


def _included(
    cells: list[dict[str, object]],
    include: list[dict[str, object]],
    axes: dict[str, list[object]],
) -> list[dict[str, object]]:
    """Apply ``include`` rows: extend the cells they fit, or add them as cells."""
    extra: list[dict[str, object]] = []
    for row in include:
        fits = [cell for cell in cells if _matches(cell, row, axes)]
        if not (fits and axes):
            extra.append(dict(row))
            continue
        for cell in fits:
            cell.update({k: v for k, v in row.items() if k not in axes})
    return cells + extra


def _matrix_parts(
    job: dict[str, object],
) -> (
    tuple[dict[str, list[object]], list[dict[str, object]], list[dict[str, object]]]
    | None
):
    """Return a job's axes, include rows and exclude rows, or ``None`` if unreadable."""
    strategy = job.get("strategy")
    matrix = strategy.get("matrix") if isinstance(strategy, dict) else None
    if not isinstance(matrix, dict):
        return None
    axes = {k: v for k, v in matrix.items() if k not in {"include", "exclude"}}
    include = _dict_rows(matrix.get("include"))
    exclude = _dict_rows(matrix.get("exclude"))
    if include is None or exclude is None:
        return None
    if any(not isinstance(values, list) for values in axes.values()):
        return None
    return axes, include, exclude


def _cells(job: dict[str, object]) -> list[dict[str, object]] | None:
    """Expand a job's matrix into its cells, or ``None`` when it cannot be known.

    Axes form a product, ``exclude`` removes the cells it matches, and each
    ``include`` row extends every cell it does not contradict on an original
    axis, or becomes a cell of its own. A dynamic or malformed matrix, or one
    that expands to nothing, is ``None``, so the gate fails closed.
    """
    if not _has_matrix(job):
        return [{}]
    parts = _matrix_parts(job)
    if parts is None:
        return None
    axes, include, exclude = parts
    cells = [
        cell
        for cell in _product(axes)
        if not any(_matches(cell, row, row) for row in exclude)
    ]
    return _included(cells, include, axes) or None


def _text(value: object) -> str:
    """Render a matrix value the way GitHub does in an expression."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value)


def _has_matrix(job: dict[str, object]) -> bool:
    """Return whether a job declares a matrix."""
    strategy = job.get("strategy")
    return isinstance(strategy, dict) and "matrix" in strategy


def _check_names(job_id: str, job: dict[str, object]) -> list[str] | None:
    """Return the sorted check names a job publishes, one per matrix cell.

    ``None`` means a name could not be fully resolved from the expanded matrix,
    which the caller treats as a mismatch. A matrix job whose name never
    mentions the matrix is also ``None``: GitHub decorates such names with the
    cell's values, and this reader does not guess how.
    """
    cells = _cells(job)
    template = str(job.get("name", job_id))
    if cells is None or (_has_matrix(job) and "matrix" not in template):
        return None
    names: list[str] = []
    for cell in cells:

        def substitute(match: re.Match[str], cell: dict[str, object] = cell) -> str:
            """Replace a matrix reference with the cell's value, if it has one."""
            key = match["dot"] or match["index"]
            return _text(cell[key]) if key in cell else match.group(0)

        rendered = _MATRIX_REFERENCE.sub(substitute, template)
        if "${{" in rendered:
            return None
        names.append(rendered)
    return sorted(names)


def _needs(job: dict[str, object]) -> list[str]:
    """Return the job identifiers a job lists in ``needs``."""
    needs = job.get("needs")
    if isinstance(needs, str):
        return [needs]
    return (
        [item for item in needs if isinstance(item, str)]
        if isinstance(needs, list)
        else []
    )


def _is_classifier(uses: str) -> bool:
    """Return whether a ``uses`` reference names the classifier, and nothing else."""
    return uses == LOCAL_CLASSIFIER or uses.startswith(REMOTE_CLASSIFIER)


def _changes_is_the_classifier(every: dict[str, dict[str, object]]) -> bool:
    """Return whether ``changes`` publishes the approved classifier's output."""
    job = every.get("changes")
    if job is None:
        return False
    outputs = job.get("outputs")
    value = outputs.get("config-only") if isinstance(outputs, dict) else None
    match = _OUTPUT_REFERENCE.match(value) if isinstance(value, str) else None
    if match is None:
        return False
    return any(
        step.get("id") == match["step"] and _is_classifier(str(step.get("uses", "")))
        for step in steps(job)
    )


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
        ``True`` only when the job's whole condition is the lane gate, its
        ``changes`` dependency runs the approved classifier, and another job
        that needs ``changes`` runs on the shim gate under exactly the same
        resolved check names.
    """
    every = jobs(document)
    lane_id = next((key for key, job in every.items() if job is lane), None)
    if lane_id is None or not _lane_is_wired(every, lane):
        return False
    wanted = _check_names(lane_id, lane)
    return wanted is not None and any(
        _is_shim(job) and _check_names(key, job) == wanted
        for key, job in every.items()
        if job is not lane
    )


def _lane_is_wired(
    every: dict[str, dict[str, object]], lane: dict[str, object]
) -> bool:
    """Return whether a lane carries the gate and needs the approved classifier."""
    return (
        _terms(lane.get("if")) == LANE_GATE
        and "changes" in _needs(lane)
        and _changes_is_the_classifier(every)
    )


def _is_shim(job: dict[str, object]) -> bool:
    """Return whether a job runs on the shim gate and needs ``changes``."""
    return _terms(job.get("if")) == SHIM_GATE and "changes" in _needs(job)
