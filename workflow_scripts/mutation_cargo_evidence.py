"""Reconcile cargo-mutants 27.x artefacts against the detection matrix."""

from __future__ import annotations

import json
import typing as typ

if __package__:
    from .execution_evidence import ExecutionEvidence
else:
    from execution_evidence import ExecutionEvidence

if typ.TYPE_CHECKING:
    from pathlib import Path


def _mutant_id(mutant: object) -> str:
    """Use the package and location-bearing name from cargo-mutants."""
    match mutant:
        case {"package": str(package), "name": str(name)} if name and package:
            return f"{package}:{name}"
        case _:
            msg = "missing mutant identity"
            raise ValueError(msg)


def _read_shard(directory: Path, version: str) -> ExecutionEvidence:
    """Match the tool's separately published discovery and result lists."""
    inventory = json.loads((directory / "mutants.json").read_text(encoding="utf-8"))
    if not isinstance(inventory, list):
        msg = "invalid mutant inventory"
        raise TypeError(msg)
    expected = tuple(_mutant_id(item) for item in inventory)
    path = directory / "outcomes.json"
    # cargo-mutants 27.1 writes only mutants.json on its zero-work fast path.
    if not expected and not path.exists():
        return ExecutionEvidence((), ())
    report = json.loads(path.read_text(encoding="utf-8"))
    match report:
        case {"outcomes": list(rows), "cargo_mutants_version": str(actual)} if (
            not version or version == actual
        ):
            return _read_outcomes(expected, rows)
        case _:
            msg = "missing outcomes or unexpected cargo-mutants version"
            raise ValueError(msg)


def _read_outcomes(expected: tuple[str, ...], rows: list[object]) -> ExecutionEvidence:
    """Require a successful original baseline and one outcome per mutant."""
    outcomes: list[tuple[str, str]] = []
    baseline = False
    for row in rows:
        match row:
            case {"scenario": "Baseline", "summary": "Success"} if not baseline:
                baseline = True
            case {"scenario": {"Mutant": mutant}, "summary": str(status)}:
                outcomes.append((_mutant_id(mutant), status))
            case _:
                msg = "malformed outcome or unsuccessful baseline"
                raise ValueError(msg)
    if not baseline:
        msg = "missing baseline"
        raise ValueError(msg)
    return ExecutionEvidence(expected, tuple(outcomes))


def _expected_shards(matrix: str) -> dict[str, dict[str, object]]:
    """Build the artefact manifest from detection, independently of uploads."""
    match json.loads(matrix):
        case {"include": list(entries)} if entries:
            pass
        case _:
            msg = "invalid or empty expected matrix"
            raise ValueError(msg)
    expected: dict[str, dict[str, object]] = {}
    counts: dict[str, int] = {}
    observed: dict[str, int] = {}
    for entry in entries:
        match entry:
            case {
                "slug": str(slug),
                "shard": int(index),
                "shard_count": int(count),
            } if (
                slug
                and type(index) is int
                and type(count) is int
                and 0 <= index < count
            ):
                name = f"mutation-report-{slug}-{index}"
            case _:
                msg = "invalid expected shard"
                raise ValueError(msg)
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


def reconcile_reports(
    root: Path,
    matrix: str,
    version: str,
    *,
    provenance: dict[str, object],
    allowed: frozenset[str],
) -> dict[str, ExecutionEvidence]:
    """Verify every expected shard, preserving timeout and survivor outcomes.

    Parameters
    ----------
    root : Path
        Downloaded report directory.
    matrix : str
        Exact JSON matrix emitted by the detect job.
    version : str
        Requested cargo-mutants version, or an empty string for latest.
    provenance : dict[str, object]
        Source, workflow and configuration identity expected by the reporter.
    allowed : frozenset[str]
        Supported cargo-mutants summary names.

    Returns
    -------
    dict[str, ExecutionEvidence]
        Validated evidence keyed by artefact name.

    Raises
    ------
    ValueError
        A shard, inventory or baseline is invalid or missing.
    OSError
        A required file could not be read.
    """
    expected = _expected_shards(matrix)
    actual = {item.name for item in root.glob("mutation-report-*")}
    if actual != expected.keys():
        msg = f"mismatched mutation reports: {sorted(actual ^ expected.keys())}"
        raise ValueError(msg)
    reports: dict[str, ExecutionEvidence] = {}
    seen: set[tuple[str, str]] = set()
    for name, target in expected.items():
        slug = str(target["slug"])
        stamp = json.loads((root / name / "execution.json").read_text(encoding="utf-8"))
        if stamp != {**provenance, "target": target, "outcome": "success"}:
            msg = f"incomplete execution or mismatched provenance for {name}"
            raise ValueError(msg)
        evidence = _read_shard(root / name, version)
        evidence.validate(allowed=allowed)
        for identifier in evidence.expected_ids:
            key = slug, identifier
            if key in seen:
                msg = f"overlapping shard inventories for {slug}"
                raise ValueError(msg)
            seen.add(key)
        reports[name] = evidence
    return reports
