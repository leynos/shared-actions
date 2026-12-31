"""Exercise discovery, failure polarity, preflight and interruption contracts."""

import io
import json
import sys
from pathlib import Path

import pytest

from workflow_scripts import verify_heavy
from workflow_scripts.execution_evidence import ExecutionEvidence
from workflow_scripts.heavy_verification import (
    Budget,
    Checkpoint,
    FuzzProgress,
    Observation,
    verify,
)
from workflow_scripts.tests.markdown_examples import load_examples


@pytest.mark.parametrize("lane", ["loom", "verus", "property"])
def test_negative_control(lane: str) -> None:
    """Only execution with a detected invalid control can qualify the lane."""
    controls = frozenset({"invalid"})
    inventory = (lane, "invalid")
    for result in ("passed", "rejected"):
        work = ExecutionEvidence(inventory, ((lane, "passed"), ("invalid", result)))
        if result == "passed":
            with pytest.raises(ValueError, match="unexpected"):
                verify(Observation(work, controls))
        else:
            verify(Observation(work, controls))


@pytest.mark.parametrize(
    "work",
    [
        ExecutionEvidence((), ()),
        ExecutionEvidence(("model",), ()),
        ExecutionEvidence(("model",), (("model", "listed"),)),
        ExecutionEvidence(("model",), (("model", "rejected"),)),
    ],
)
def test_no_false_success(work: ExecutionEvidence) -> None:
    """Discovery and ordinary failures cannot masquerade as verification."""
    with pytest.raises(ValueError, match=r"positive|outcome|unexpected|inventory"):
        verify(Observation(work))


def test_timeout() -> None:
    """Preserve partial observations for replay even when the last test passed."""
    work = ExecutionEvidence(("model",), (("model", "passed"),))
    with pytest.raises(ValueError, match="partial"):
        verify(Observation(work, interrupted=True))


def test_harvest() -> None:
    """An image failure or an unexecuted probe leaves triage disabled."""
    crash = ("seeded",)
    assert not FuzzProgress(
        None, probe_passed=False, iterations=0, crashes=crash
    ).harvest()
    assert not FuzzProgress(
        "local", probe_passed=False, iterations=1, crashes=crash
    ).harvest()
    assert not FuzzProgress(
        "local", probe_passed=True, iterations=0, crashes=crash
    ).harvest()
    assert (
        FuzzProgress("local", probe_passed=True, iterations=1, crashes=crash).harvest()
        == crash
    )


def test_budget() -> None:
    """Reject oversubscribed layers while permitting an exact job fit."""
    Budget(3, 2, 5, 6, 8, 2)
    for limits in [(0, 1, 2, 3, 4, 1), (2, 2, 3, 4, 5, 1), (1, 1, 2, 3, 4, 2)]:
        with pytest.raises(ValueError, match=r"positive|headroom"):
            Budget(*limits)


def test_checkpoint_retains_partial_inventory() -> None:
    """Timeout after one model must retain its evidence and the pending model."""
    work = ExecutionEvidence(("first", "second"), (("first", "passed"),))
    record = Checkpoint(
        source_sha="a" * 40,
        configuration_digest="b" * 64,
        tool="loom 0.7",
        budget=Budget(3, 2, 5, 6, 8, 2),
        observation=Observation(work, interrupted=True),
        elapsed_seconds=5,
        replay="seed-42",
        reason="timeout",
    ).record()
    assert record["status"] == "partial"
    assert record["expected_ids"] == work.expected_ids
    assert record["outcomes"] == work.outcomes
    assert record["replay"] == "seed-42"


@pytest.mark.parametrize(
    "scenario",
    [
        (None, [], "partial"),
        ("local", ["negative"], "complete"),
        ("local", [], "failed"),
    ],
)
def test_fuzz_report(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    scenario: tuple[str | None, list[str], str],
) -> None:
    """Replay the documented control, requiring a real harvest after preflight."""
    image, crashes, status = scenario
    guide = Path(__file__).resolve().parents[2] / "docs/heavy-verification.md"
    report = json.loads(load_examples(guide)["control"].body)
    report["fuzz"] = {
        "image_id": image,
        "probe_passed": bool(image),
        "iterations": int(bool(image)),
        "crashes": crashes,
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(report)))
    assert verify_heavy._main() == int(status != "complete")
    observed = json.loads(capsys.readouterr().out)
    assert observed["status"] == status
    assert observed["harvest"] == crashes
