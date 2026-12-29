"""Mutation assurance is measured against detection, never the download count."""

from __future__ import annotations

import json
import runpy
from pathlib import Path

import pytest

from workflow_scripts import mutation_summarize_cargo
from workflow_scripts.mutation_cargo_evidence import reconcile_reports

PROVENANCE = {"source_sha": "abc", "configuration_digest": "123"}
TARGET = {"slug": "root", "shard": 0, "shard_count": 1}
MUTANT = {"name": "src/lib.rs:3:7: replace + with -", "package": "example"}
VERSION = "27.1.0"
ALLOWED = frozenset({"MissedMutant", "Unviable", "Timeout", "CaughtMutant"})


def _write(directory: Path, name: str, data: object) -> None:
    """Write one downloaded JSON file."""
    (directory / name).write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def shard(tmp_path: Path) -> Path:
    """Capture one explicitly discovered survivor with a passing baseline."""
    directory = tmp_path / "mutation-report-root-0"
    directory.mkdir()
    _write(directory, "mutants.json", [MUTANT])
    _write(
        directory,
        "execution.json",
        {**PROVENANCE, "target": TARGET, "outcome": "success"},
    )
    _write(
        directory,
        "outcomes.json",
        {
            "cargo_mutants_version": VERSION,
            "outcomes": [
                {"scenario": "Baseline", "summary": "Success"},
                {"scenario": {"Mutant": MUTANT}, "summary": "MissedMutant"},
            ],
        },
    )
    return directory


def _check(directory: Path) -> tuple[tuple[str, str], ...]:
    """Read the report for the single expected target."""
    reports = reconcile_reports(
        directory.parent,
        json.dumps({"include": [TARGET]}),
        VERSION,
        provenance=PROVENANCE,
        allowed=ALLOWED,
    )
    return reports[directory.name].outcomes


def test_survivor_is_complete_evidence(shard: Path) -> None:
    """A surviving mutant is evidence of execution."""
    assert _check(shard) == ((f"example:{MUTANT['name']}", "MissedMutant"),)


def test_empty_shard_requires_an_explicit_inventory(shard: Path) -> None:
    """The pinned tool omits outcomes on its zero-work fast path."""
    _write(shard, "mutants.json", [])
    (shard / "outcomes.json").unlink()
    assert _check(shard) == ()
    (shard / "mutants.json").unlink()
    with pytest.raises(FileNotFoundError):
        _check(shard)


@pytest.mark.parametrize(
    ("name", "replacement"),
    [
        ("execution.json", {**PROVENANCE, "source_sha": "wrong"}),
        ("mutants.json", []),
        ("mutants.json", [MUTANT, MUTANT]),
        ("outcomes.json", {"outcomes": []}),
        ("outcomes.json", {"outcomes": [], "cargo_mutants_version": VERSION}),
    ],
)
def test_inconsistent_evidence_fails(
    shard: Path, name: str, replacement: object
) -> None:
    """Incomplete and malformed reports cannot promote a partial run."""
    _write(shard, name, replacement)
    with pytest.raises(ValueError, match=r"inventory|provenance|baseline|outcomes"):
        _check(shard)


def test_missing_shard_is_not_empty(shard: Path) -> None:
    """Detection still expects a shard when its download never arrived."""
    shard.rename(shard.parent / "other")
    with pytest.raises(ValueError, match="mismatched mutation reports"):
        _check(shard)


def test_detection_must_declare_every_expected_leg(shard: Path) -> None:
    """A missing leg in detection must fail even when every upload arrived."""
    with pytest.raises(ValueError, match="incomplete detection matrix"):
        reconcile_reports(
            shard.parent,
            json.dumps({"include": [{**TARGET, "shard_count": 2}]}),
            VERSION,
            provenance=PROVENANCE,
            allowed=ALLOWED,
        )


def test_malformed_inventory_is_not_an_empty_shard(shard: Path) -> None:
    """An object cannot substitute for the tool's list of mutants."""
    _write(shard, "mutants.json", {})
    with pytest.raises(TypeError, match="invalid mutant inventory"):
        _check(shard)


def test_summary_uses_the_shard_step_provenance(
    shard: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live worker entry point and report CLI must agree on identity."""
    monkeypatch.chdir(shard.parent)
    (shard.parent / "mutants.out").mkdir()
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    monkeypatch.setenv("MUTATION_SETTINGS", '{"extra-args": ""}')
    monkeypatch.setenv("MUTATION_WORKFLOW_REF", "b" * 40)
    monkeypatch.setenv("MUTATION_DIRECTORY", ".")
    monkeypatch.setenv("MUTATION_TARGET", json.dumps(TARGET))
    monkeypatch.setenv("MUTATION_OUTCOME", "success")
    monkeypatch.setenv("INPUT_EXPECTED_MATRIX", json.dumps({"include": [TARGET]}))
    monkeypatch.setenv("INPUT_TOOL_VERSION", VERSION)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", "summary.md")
    scripts = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(scripts))
    runpy.run_path(str(scripts / "mutation_provenance.py"), run_name="__main__")
    (shard.parent / "mutants.out" / "execution.json").replace(shard / "execution.json")
    mutation_summarize_cargo.main(report_root=".")
    text = (shard.parent / "summary.md").read_text(encoding="utf-8")
    assert "Execution evidence: complete." in text
    monkeypatch.setenv("GITHUB_SHA", "c" * 40)
    with pytest.raises(SystemExit):
        mutation_summarize_cargo.main(report_root=".")
