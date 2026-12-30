"""The action scripts' inputs, outputs, annotations and exit statuses."""

from __future__ import annotations

import json
import sys
import typing as typ
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import admit
import fc_admission
import fc_check
import run_fresh_consumer
from fc_fakes import FakeCargo
from fc_model import FreshConsumerError


def _report(verdict: str) -> dict:
    """Return a report with one warned and one judged library."""
    return {
        "source": "workspace",
        "verdict": verdict,
        "libraries": [
            {
                "name": "w",
                "verdict": "warning",
                "message": "no table",
                "selections": [],
            },
            {"name": "j", "verdict": verdict, "selections": []},
        ],
    }


@pytest.fixture
def outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the action's files into a temporary directory."""
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    monkeypatch.setenv("INPUT_REPORT_PATH", str(tmp_path / "report.json"))
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    return tmp_path


@pytest.mark.parametrize("case", [("pass", 0), ("fail", 1)])
def test_the_verdict_sets_outputs_and_status(
    outputs: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, int],
) -> None:
    """The report, outputs, summary, warning and exit status agree.

    Parameters
    ----------
    outputs:
        Where the action writes.
    monkeypatch, capsys:
        Pytest's fixtures.
    case:
        The check's verdict and the expected exit status.
    """
    verdict, status = case
    monkeypatch.setattr(fc_check, "check", lambda *_: _report(verdict))

    assert run_fresh_consumer.main() == status, verdict
    written = (outputs / "output").read_text(encoding="utf-8")
    assert f"verdict={verdict}\n" in written, written
    assert json.loads((outputs / "report.json").read_text())["verdict"] == verdict, (
        "the report is written"
    )
    assert "Fresh consumer" in (outputs / "summary").read_text(), "a summary"
    printed = capsys.readouterr().out
    assert "::warning title=fresh-consumer::w: no table" in printed, printed


def test_an_unreadable_source_is_an_error_annotation(
    outputs: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A named condition fails the step without a traceback."""

    def refuse(*_: object) -> typ.NoReturn:
        """Raise as an unreadable source would."""
        message = "no such source%0A\r\nnext"
        raise FreshConsumerError(message)

    monkeypatch.setattr(fc_check, "check", refuse)

    assert run_fresh_consumer.main() == 1, "the step fails"
    printed = capsys.readouterr().out
    assert "::error title=fresh-consumer::no such source%250A%0D%0Anext" in printed, (
        printed
    )


def test_inputs_only_locate_what_is_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each input becomes one field of the request."""
    monkeypatch.setenv("INPUT_SOURCE", "registry ")
    monkeypatch.setenv("INPUT_MANIFEST_PATH", str(tmp_path / "Cargo.toml"))
    monkeypatch.setenv("INPUT_CANDIDATE_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("INPUT_PACKAGES", "a@1.0.0\n b")
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)

    request = run_fresh_consumer.request_from_environment()

    assert request == fc_check.Request(
        "registry", tmp_path / "Cargo.toml", tmp_path, ("a@1.0.0", "b"), None
    ), request


@pytest.mark.parametrize(("problems", "status"), [([], 0), (["differs"], 1)])
def test_admission_exits_on_its_problems(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    problems: list[str],
    status: int,
) -> None:
    """Any problem blocks the upload.

    Parameters
    ----------
    tmp_path, monkeypatch:
        Pytest's fixtures.
    problems:
        What admission finds.
    status:
        The expected exit status.
    """
    (tmp_path / "report.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("INPUT_REPORT_PATH", str(tmp_path / "report.json"))
    monkeypatch.setenv("INPUT_CANDIDATE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(fc_check.Runtime, "cargo", lambda *_: FakeCargo({}))
    monkeypatch.setattr(fc_admission, "admit", lambda *_: problems)

    assert admit.main() == status, problems
