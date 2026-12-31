"""Capture each coverage CLI's complete output contract with stable paths."""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from script_loader import load_script_module

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from syrupy.assertion import SnapshotAssertion


@pytest.fixture
def check_outputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    snapshot: SnapshotAssertion,
) -> cabc.Callable[[Path], None]:
    """Capture console and output file records in an isolated directory."""
    monkeypatch.chdir(tmp_path)

    def check(output: Path) -> None:
        """Compare both streams with the snapshot for this invocation."""
        assert (
            output.read_text().split("\n"),
            capsys.readouterr().out.split("\n"),
        ) == snapshot

    return check


@pytest.mark.parametrize("fmt", ["lcov", "cobertura"])
def test_rust_outputs(
    fmt: str,
    monkeypatch: pytest.MonkeyPatch,
    check_outputs: cabc.Callable[[Path], None],
) -> None:
    """Capture the Rust report with previous coverage and actual line counts."""
    runner = load_script_module(monkeypatch, "run_rust")
    out = Path("report")
    output = Path("outputs")
    baseline = Path("baseline")
    baseline.write_text("81.5")
    out.write_text(
        "LF:3\nLH:2\nend_of_record\n"
        if fmt == "lcov"
        else "<coverage lines-covered='2' lines-valid='3'/>"
    )
    monkeypatch.setattr(runner, "_produce_report", lambda *_args: "")
    runner.main(
        out,
        lang="rust",
        fmt=fmt,
        github_output=output,
        baseline_file=baseline,
    )
    check_outputs(output)


@pytest.mark.parametrize(("fmt", "workers"), [("coveragepy", ""), ("cobertura", "2")])
def test_python_outputs(
    fmt: str,
    workers: str,
    monkeypatch: pytest.MonkeyPatch,
    check_outputs: cabc.Callable[[Path], None],
) -> None:
    """Capture serial and parallel output, including an optional baseline."""
    runner = load_script_module(monkeypatch, "run_python")
    output = Path("outputs")
    baseline = Path("baseline")
    if workers:
        baseline.write_text("74")
    monkeypatch.setattr(runner, "_run_coverage", lambda *_args: "75.00")
    runner.main(
        Path("report"),
        "python",
        fmt,
        output,
        baseline,
        pytest_workers=workers,
    )
    check_outputs(output)
