"""Verify pure mutation outcomes and reporting at the execution boundary.

``mutation_cargo_outcome`` decisions consume explicit observations. The runner
performs silent filesystem reads and reports the resulting events. Local fake
providers verify that execution uses the injected command lookup dependency;
``test_mutation_cargo_entrypoints`` checks the native subprocess entrypoints.
"""

from __future__ import annotations

import pathlib
import typing as typ
from unittest import mock

import pytest

from workflow_scripts import mutation_cargo_inventory as inventory_queries
from workflow_scripts import mutation_run_cargo as runner
from workflow_scripts.mutation_cargo_command import MutantsInvocation
from workflow_scripts.mutation_cargo_inventory import InventoryFailure, read_inventory
from workflow_scripts.mutation_cargo_outcome import MutationResult, decide_outcome

if typ.TYPE_CHECKING:
    from workflow_scripts.mutation_cargo_command import CommandProvider


class _FakeCargo:
    """Record bound Cargo arguments and return a selected process status."""

    def __init__(self, status: int) -> None:
        """Keep the command's intended process exit status."""
        self.status = status
        self.arguments: tuple[str, ...] = ()

    def __getitem__(self, arguments: list[str]) -> _FakeCargo:
        """Capture the requested Cargo arguments and return this command."""
        self.arguments = tuple(arguments)
        return self

    def with_cwd(self, _directory: str) -> _FakeCargo:
        """Retain the fake command when preparation binds its directory."""
        return self

    def __and__(self, _operator: object) -> int:
        """Return the configured status when Plumbum applies RETCODE."""
        return self.status


class _FakeProvider:
    """Expose only Cargo lookup and record its use."""

    def __init__(self, command: _FakeCargo) -> None:
        """Hold the fake command returned for Cargo lookup."""
        self.command = command
        self.lookups: list[str] = []

    def __getitem__(self, name: str) -> _FakeCargo:
        """Resolve one executable by name."""
        self.lookups.append(name)
        return self.command


@pytest.mark.parametrize(
    "case",
    [
        (
            MutationResult(code=0, enumerated=7, sharded=False),
            False,
            (True, "all mutants caught"),
        ),
        (
            MutationResult(code=0, enumerated=None, sharded=False),
            False,
            (True, "all mutants caught"),
        ),
        (
            MutationResult(code=0, enumerated=0, sharded=False),
            False,
            (False, runner.NO_MUTANTS),
        ),
        (
            MutationResult(code=0, enumerated=0, sharded=False),
            True,
            (True, f"{runner.NO_MUTANTS} (allowed)"),
        ),
        (
            MutationResult(code=0, enumerated=0, sharded=True),
            False,
            (True, f"{runner.NO_MUTANTS} in this shard"),
        ),
        (
            MutationResult(code=2, enumerated=None, sharded=False),
            False,
            (True, "missed mutants"),
        ),
        (
            MutationResult(code=3, enumerated=None, sharded=False),
            False,
            (True, "test timeouts"),
        ),
        (
            MutationResult(code=4, enumerated=None, sharded=False),
            False,
            (False, "baseline tests failing"),
        ),
        (
            MutationResult(code=88, enumerated=None, sharded=False),
            False,
            (False, "unexpected exit code"),
        ),
    ],
    ids=[
        "populated",
        "unknown",
        "empty-error",
        "empty-allowed",
        "empty-shard",
        "missed",
        "timeouts",
        "baseline-failure",
        "unexpected-failure",
    ],
)
def test_explicit_results_cover_empty_and_tool_exit_decisions(
    case: tuple[MutationResult, bool, tuple[bool, str]],
) -> None:
    """Pure decisions distinguish empty, sharded, unknown and failing results.

    Parameters
    ----------
    case : tuple[MutationResult, bool, tuple[bool, str]]
        Explicit observations, allowance, and expected success and outcome.
    """
    result, allowed, expected = case
    assert decide_outcome(result, allow_no_mutants=allowed) == expected, (
        f"Unexpected decision for {result!r} with allowance {allowed}"
    )


def test_inventory_query_is_silent_and_unknown_is_not_empty(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Filesystem reads return counts without emitting output or metrics.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Isolated directory containing the authored inventory.
    capsys : pytest.CaptureFixture[str]
        Captures output to verify that acquisition remains silent.
    """
    inventory = tmp_path / "mutants.out" / "mutants.json"
    inventory.parent.mkdir()
    inventory.write_text("[]", encoding="utf-8")
    assert inventory_queries.read_inventory(inventory).enumerated == 0, (
        "An empty JSON array must produce an explicit zero"
    )
    inventory.write_text('{"count": 0}', encoding="utf-8")
    assert read_inventory(inventory).failure == InventoryFailure.NON_LIST, (
        "The explicit observation must identify a non-list payload"
    )
    assert inventory_queries.read_inventory(inventory).enumerated is None, (
        "A non-list inventory must remain unknown"
    )
    inventory.write_text("{", encoding="utf-8")
    assert read_inventory(inventory).failure == InventoryFailure.MALFORMED, (
        "The explicit observation must identify malformed JSON"
    )
    assert inventory_queries.read_inventory(inventory).enumerated is None, (
        "Malformed JSON must remain unknown"
    )
    inventory.unlink()
    assert read_inventory(inventory).failure == InventoryFailure.MISSING, (
        "The explicit observation must identify a missing file"
    )
    assert inventory_queries.read_inventory(inventory).enumerated is None, (
        "A missing inventory must remain unknown"
    )

    def read_denied(_path: pathlib.Path) -> str:
        """Simulate a reader that cannot acquire the file."""
        message = "inventory access denied"
        raise PermissionError(message)

    denied = read_inventory(inventory, reader=read_denied)
    assert denied.failure == InventoryFailure.UNREADABLE, (
        "An access failure must retain its distinct acquisition reason"
    )
    assert capsys.readouterr().out == "", "The query must not report or annotate"


def test_unknown_inventory_reports_warning_between_exit_and_outcome(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Unknown inventory stays successful and reports in the established order.

    Parameters
    ----------
    capsys : pytest.CaptureFixture[str]
        Captures the warning and ordered inventory and outcome events.
    """
    inventory = pathlib.Path("unreadable-location") / runner.MUTANT_INVENTORY
    runner.report_outcome(
        result=MutationResult(code=0, enumerated=None, sharded=False),
        output_dir="unreadable-location",
        allow_no_mutants=False,
    )
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "mutation_cargo_exit_code=0", "Exit code must report first"
    assert lines[1] == (
        "::warning title=Mutation testing::the mutant inventory at "
        f"{inventory} could not be read, "
        "so an empty run cannot be told from a full one"
    ), "Unknown inventory must retain its exact warning"
    assert lines[2] == "mutation_cargo_inventory=unreadable", (
        "Unknown inventory must report its metric after the warning"
    )
    assert lines[3] == "mutation_cargo_outcome=all mutants caught", (
        "Unknown inventory must preserve the informative result"
    )


def test_populated_inventory_reports_in_contract_order(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A known populated inventory is reported between exit and outcome.

    Parameters
    ----------
    capsys : pytest.CaptureFixture[str]
        Captures the explicit result's event sequence.
    """
    runner.report_outcome(
        result=MutationResult(code=0, enumerated=7, sharded=False),
        output_dir="unused",
        allow_no_mutants=False,
    )
    assert capsys.readouterr().out.splitlines() == [
        "mutation_cargo_exit_code=0",
        "mutation_cargo_inventory=readable",
        "mutation_cargo_outcome=all mutants caught",
    ], "A populated run must preserve the established event order"


@pytest.mark.parametrize(
    "case",
    [
        (
            MutationResult(code=0, enumerated=0, sharded=False),
            False,
            (
                "::error title=Mutation testing::no mutants were found, so this run "
                "proved nothing; widen the filters, or set allow-no-mutants: true if "
                "an empty run is expected here"
            ),
            "no mutants found",
            1,
        ),
        (
            (
                MutationResult(code=0, enumerated=0, sharded=False),
                True,
                (
                    "::notice title=Mutation testing::no mutants were found, "
                    "which this caller has declared expected"
                ),
                "no mutants found (allowed)",
                None,
            )
        ),
        (
            (
                MutationResult(code=0, enumerated=0, sharded=True),
                False,
                None,
                "no mutants found in this shard",
                None,
            )
        ),
    ],
    ids=["empty-error", "empty-allowed", "empty-shard"],
)
def test_empty_result_reports_annotation_before_outcome(
    case: tuple[MutationResult, bool, str | None, str, int | None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Empty policy annotations precede the outcome and retain failure status.

    Parameters
    ----------
    case : tuple[MutationResult, bool, str | None, str, int | None]
        Result, allowance, annotation, outcome, and optional failure status.
    capsys : pytest.CaptureFixture[str]
        Captures annotations and events for order and text checks.
    """
    result, allowed, annotation, outcome, status = case
    if status is None:
        runner.report_outcome(
            result=result, output_dir="unused", allow_no_mutants=allowed
        )
    else:
        with pytest.raises(SystemExit) as raised:
            runner.report_outcome(
                result=result, output_dir="unused", allow_no_mutants=allowed
            )
        assert raised.value.code == status, "An unapproved empty run must fail with 1"
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "mutation_cargo_exit_code=0", "Exit code must report first"
    assert lines[1] == "mutation_cargo_inventory=readable", (
        "A known empty inventory must report as readable"
    )
    outcome_line = f"mutation_cargo_outcome={outcome}"
    if annotation is None:
        assert lines[2] == outcome_line, "An empty shard needs no annotation"
    else:
        assert lines[2] == annotation, "The empty-run annotation text must persist"
        assert lines[3] == outcome_line, "Outcome must follow its annotation"


def test_main_uses_provider_and_skips_inventory_for_nonzero_exit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An injected provider owns lookup and nonzero exits skip inventory reads.

    Parameters
    ----------
    capsys : pytest.CaptureFixture[str]
        Captures the fake execution's existing event contract.
    """
    cargo = _FakeCargo(status=2)
    provider = _FakeProvider(cargo)
    with mock.patch.object(inventory_queries, "read_inventory") as read_inventory:
        runner.main(
            invocation=MutantsInvocation(files=("src/lib.rs",)),
            provider=typ.cast("CommandProvider", provider),
        )
    read_inventory.assert_not_called()
    assert provider.lookups == ["cargo"], "The injected provider must resolve Cargo"
    assert cargo.arguments == (
        "mutants",
        "--in-place",
        "--timeout-multiplier",
        "3",
        "--file",
        "src/lib.rs",
    ), "The provider must receive the ordinary ordered Cargo arguments"
    assert capsys.readouterr().out.splitlines() == [
        (
            'mutation_cargo_command=["cargo", "mutants", "--in-place", '
            '"--timeout-multiplier", "3", "--file", "src/lib.rs"]'
        ),
        "mutation_cargo_rustflags_mode=inherited",
        "mutation_cargo_exit_code=2",
        "mutation_cargo_outcome=missed mutants",
    ], "An informative nonzero exit must retain its reporting contract"


def test_reporting_uses_the_final_decision_for_its_empty_run_annotation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The real decision rejects an empty run and reports it before the outcome.

    Parameters
    ----------
    capsys : pytest.CaptureFixture[str]
        Captures the annotation selected by the real outcome decision.
    """
    result = MutationResult(code=0, enumerated=0, sharded=False)
    with pytest.raises(SystemExit) as raised:
        runner.report_outcome(
            result=result, output_dir="unused", allow_no_mutants=False
        )
    assert raised.value.code == 1, "The final denial must fail the reporting edge"
    assert capsys.readouterr().out.splitlines() == [
        "mutation_cargo_exit_code=0",
        "mutation_cargo_inventory=readable",
        (
            "::error title=Mutation testing::no mutants were found, so this run "
            "proved nothing; widen the filters, or set allow-no-mutants: true if "
            "an empty run is expected here"
        ),
        "mutation_cargo_outcome=no mutants found",
    ], "The real decision's annotation and outcome must preserve their order"
