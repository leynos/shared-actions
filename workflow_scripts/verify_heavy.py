"""Check one normalized heavy verification report supplied on standard input."""

from __future__ import annotations

import json
import sys

from workflow_scripts.execution_evidence import ExecutionEvidence
from workflow_scripts.heavy_verification import (
    Budget,
    Checkpoint,
    FuzzProgress,
    Observation,
)


def _identifier(value: object) -> bool:
    """Reject missing or blank names."""
    return isinstance(value, str) and bool(value.strip())


def _names(value: object) -> tuple[str, ...]:
    """Accept an array of non-empty identifiers without deduplication."""
    if not isinstance(value, list) or not all(map(_identifier, value)):
        msg = "expected an array of identifiers"
        raise ValueError(msg)
    return tuple(value)


def _outcome(value: object) -> tuple[str, str]:
    """Read one identifier and one terminal outcome."""
    match value:
        case [str(name), str(status)]:
            return name, status
        case _:
            msg = "expected an identifier and outcome pair"
            raise ValueError(msg)


def _fuzz(value: object) -> FuzzProgress:
    """Reject malformed or absent engine observations."""
    match value:
        case {
            "image_id": (str() | None) as image,
            "probe_passed": bool(probe),
            "iterations": int(count),
            "crashes": crashes,
        } if type(count) is int and count >= 0:
            return FuzzProgress(
                image_id=image,
                probe_passed=probe,
                iterations=count,
                crashes=_names(crashes),
            )
        case _:
            msg = "invalid fuzz observation"
            raise ValueError(msg)


def _checkpoint(value: object) -> Checkpoint:
    """Normalize provenance and validate the observation before reporting."""
    match value:
        case {
            "source_sha": str(source),
            "configuration_digest": str(digest),
            "tool": str(tool),
            "bounds": dict(bounds),
            "expected_ids": expected,
            "outcomes": list(results),
            "controls": controls,
            "interrupted": bool(interrupted),
            "elapsed_seconds": int(elapsed),
            "replay": str(replay),
            "reason": str(reason),
        } if (
            all(s.strip() for s in (source, digest, tool, reason))
            and type(elapsed) is int
            and elapsed >= 0
        ):
            inventory = ExecutionEvidence(
                _names(expected), tuple(_outcome(row) for row in results)
            )
            return Checkpoint(
                source,
                digest,
                tool,
                Budget(**bounds),
                Observation(
                    inventory, frozenset(_names(controls)), interrupted=interrupted
                ),
                elapsed,
                replay,
                reason,
            )
        case _:
            msg = "invalid execution report"
            raise ValueError(msg)


def _report(value: object) -> dict[str, object]:
    """Add harvest evidence when a fuzz engine was requested."""
    checkpoint = _checkpoint(value)
    record = Checkpoint.record(checkpoint)
    match value:
        case {"fuzz": fuzz}:
            progress = _fuzz(fuzz)
        case _:
            return record
    record["harvest"] = progress.harvest()
    if not progress.started:
        record["status"] = "partial"
    elif set(progress.crashes) != checkpoint.observation.controls:
        record["status"] = "failed"
    return record


def _main() -> int:
    """Write the checkpoint even when the observation is incomplete."""
    try:
        record = _report(json.load(sys.stdin))
    except (TypeError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    print(json.dumps(record))
    return int(record["status"] != "complete")


if __name__ == "__main__":
    sys.exit(_main())
