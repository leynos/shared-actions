"""Match Cargo mutation report directories against the detection matrix."""

from __future__ import annotations

import json
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path


def _shard_key(entry: object) -> tuple[str, int, int]:
    """Read a named, in-range shard, rejecting booleans as indices."""
    match entry:
        case {"slug": str(slug), "shard": int(index), "shard_count": int(count)} if (
            slug and type(index) is int and type(count) is int and 0 <= index < count
        ):
            return slug, index, count
        case _:
            msg = "invalid expected shard"
            raise ValueError(msg)


def _matrix_entries(matrix: str) -> list[dict[str, object]]:
    """Read the explicit, nonempty matrix from detection."""
    match json.loads(matrix):
        case {"include": list(entries)} if entries:
            return entries
        case _:
            msg = "invalid or empty expected matrix"
            raise ValueError(msg)


def _expected_shards(matrix: str) -> dict[str, dict[str, object]]:
    """Build the artefact manifest from detection, independently of uploads."""
    expected: dict[str, dict[str, object]] = {}
    counts: dict[str, int] = {}
    observed: dict[str, int] = {}
    for entry in _matrix_entries(matrix):
        slug, index, count = _shard_key(entry)
        name = f"mutation-report-{slug}-{index}"
        if name in expected:
            msg = f"duplicate expected shard {name}"
            raise ValueError(msg)
        if counts.setdefault(slug, count) != count:
            msg = f"inconsistent shard count for {slug}"
            raise ValueError(msg)
        observed[slug] = observed.get(slug, 0) + 1
        expected[name] = entry
    if counts != observed:
        msg = "incomplete detection matrix"
        raise ValueError(msg)
    return expected


def match_uploads(root: Path, matrix: str) -> dict[str, dict[str, object]]:
    """Reject missing or extra reports before reading any worker data.

    Parameters
    ----------
    root : Path
        Downloaded worker report directory.
    matrix : str
        The matrix emitted by change detection.

    Returns
    -------
    dict[str, dict[str, object]]
        Requested targets keyed by their expected artefact name.

    Raises
    ------
    ValueError
        A target is malformed, absent or duplicated, or a report is unexpected.
    """
    expected = _expected_shards(matrix)
    actual = {item.name for item in root.glob("mutation-report-*")}
    if actual != expected.keys():
        msg = f"mismatched mutation reports: {sorted(actual ^ expected.keys())}"
        raise ValueError(msg)
    return expected
