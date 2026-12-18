"""Check typed inventory queries and explicit reporting of acquired results.

``mutation_cargo_inventory.read_inventory`` retains explicit failure reasons.
The runner's named count query preserves an optional integer result for direct
Python callers. Reporting announces unknown state after execution.
"""

from __future__ import annotations

import dataclasses
import typing as typ

import pytest

from workflow_scripts import mutation_cargo_inventory as inventory_queries
from workflow_scripts import mutation_run_cargo as run_cargo
from workflow_scripts.mutation_cargo_inventory import InventoryFailure, read_inventory

if typ.TYPE_CHECKING:
    from pathlib import Path


@dataclasses.dataclass(frozen=True, slots=True)
class _ReadScenario:
    """Define an inventory read result without filesystem permission tricks."""

    name: str
    content: str | None
    error: Exception | None
    enumerated: int | None
    failure: InventoryFailure | None
    detail_fragment: str


READ_SCENARIOS = (
    _ReadScenario(
        "missing",
        None,
        FileNotFoundError("inventory disappeared"),
        None,
        InventoryFailure.MISSING,
        "inventory disappeared",
    ),
    _ReadScenario(
        "permission denied",
        None,
        PermissionError("permission denied"),
        None,
        InventoryFailure.UNREADABLE,
        "permission denied",
    ),
    _ReadScenario(
        "invalid unicode",
        None,
        UnicodeError("invalid UTF-8"),
        None,
        InventoryFailure.UNREADABLE,
        "invalid UTF-8",
    ),
    _ReadScenario(
        "malformed JSON",
        "not json",
        None,
        None,
        InventoryFailure.MALFORMED,
        "Expecting value",
    ),
    _ReadScenario(
        "non-list JSON",
        '{"total": 0}',
        None,
        None,
        InventoryFailure.NON_LIST,
        "inventory must be a JSON list",
    ),
    _ReadScenario("empty inventory", "[]", None, 0, None, ""),
    _ReadScenario("populated inventory", "[{}, {}]", None, 2, None, ""),
)


class TestReadInventory:
    """Observe path acquisition and preserve detailed unknown reasons."""

    @pytest.mark.parametrize("scenario", READ_SCENARIOS, ids=lambda item: item.name)
    def test_inventory_read_is_silent_and_retains_observation(
        self,
        tmp_path: Path,
        scenario: _ReadScenario,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Use exactly one injected read and retain its path and failure detail.

        Parameters
        ----------
        tmp_path : Path
            Explicit inventory location owned by this case.
        scenario : _ReadScenario
            Authored read result or failure and its expected observation.
        capsys : pytest.CaptureFixture[str]
            Captures output to verify acquisition remains silent.
        """
        inventory = tmp_path / "mutants.out" / "mutants.json"
        requested: list[Path] = []

        def reader(path: Path) -> str:
            """Expose the selected text or acquisition failure without I/O."""
            requested.append(path)
            if scenario.error is not None:
                raise scenario.error
            assert scenario.content is not None, "Readable cases must supply text"
            return scenario.content

        observation = read_inventory(inventory, reader=reader)
        assert requested == [inventory], (
            "Acquisition must use the exact supplied path once"
        )
        assert observation.path == inventory, (
            "The observation must retain its source path"
        )
        assert observation.enumerated == scenario.enumerated, (
            "Unknown stays None, while readable lists retain their count"
        )
        assert observation.failure == scenario.failure, (
            "The observation must classify each acquisition or content failure"
        )
        if scenario.detail_fragment:
            assert scenario.detail_fragment in observation.detail, (
                "The observation must retain the failure cause or shape explanation"
            )
        else:
            assert observation.detail == "", "Successful reads need no failure detail"
        captured = capsys.readouterr()
        assert captured.out == captured.err == "", (
            "Inventory acquisition must be silent"
        )


class TestTypedInventoryRead:
    """Read structured observations from inventory files."""

    def test_it_counts_the_listed_mutants(self, tmp_path: Path) -> None:
        """The inventory is a JSON list, one entry per mutant."""
        inventory = tmp_path / "mutants.out" / "mutants.json"
        inventory.parent.mkdir(parents=True)
        inventory.write_text('[{"function": "a"}, {"function": "b"}]', encoding="utf-8")

        observation = inventory_queries.read_inventory(inventory)
        assert observation.enumerated == 2, "each inventory entry is one mutant"

    def test_an_empty_inventory_counts_zero(self, tmp_path: Path) -> None:
        """An empty list is the shape of a run that found nothing."""
        inventory = tmp_path / "mutants.out" / "mutants.json"
        inventory.parent.mkdir(parents=True)
        inventory.write_text("[]", encoding="utf-8")

        observation = inventory_queries.read_inventory(inventory)
        assert observation.enumerated == 0, (
            "an empty list is a run that enumerated nothing"
        )

    def test_named_count_query_preserves_optional_result(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Keep the explicit direct-caller query silent for known and unknown data."""
        inventory = tmp_path / "mutants.out" / "mutants.json"
        inventory.parent.mkdir(parents=True)
        inventory.write_text("[{}]", encoding="utf-8")
        assert run_cargo.read_inventory_count_or_unknown(str(tmp_path)) == 1, (
            "The named query must preserve a populated count"
        )
        inventory.unlink()
        assert run_cargo.read_inventory_count_or_unknown(str(tmp_path)) is None, (
            "The named query must preserve unknown as None"
        )
        captured = capsys.readouterr()
        assert captured.out == captured.err == "", "The named query must remain silent"

    @pytest.mark.parametrize(
        ("content", "reason"),
        [
            (None, "absent"),
            ("not json", "unparseable"),
            ('{"total": 0}', "not-a-list"),
        ],
        ids=["absent", "unparseable", "not-a-list"],
    )
    def test_an_unreadable_inventory_is_unknown_not_zero(
        self, tmp_path: Path, content: str | None, reason: str
    ) -> None:
        """Unknown must never be confused with zero.

        A cargo-mutants that stops writing the file, or writes it
        elsewhere, would otherwise fail every caller's run at once.
        """
        inventory = tmp_path / "mutants.out" / "mutants.json"
        if content is not None:
            inventory.parent.mkdir(parents=True)
            inventory.write_text(content, encoding="utf-8")

        expected_failure = {
            "absent": InventoryFailure.MISSING,
            "unparseable": InventoryFailure.MALFORMED,
            "not-a-list": InventoryFailure.NON_LIST,
        }[reason]
        observation = inventory_queries.read_inventory(inventory)
        assert observation.enumerated is None, (
            f"an {reason} inventory must read as unknown, never as zero"
        )
        assert observation.failure == expected_failure, (
            f"an {reason} inventory must preserve its typed failure reason"
        )


class TestUnreadableInventoryIsAnnounced:
    """Unknown must be visible, not merely safe."""

    def test_a_missing_inventory_warns_and_reports_a_metric(
        self, tmp_path: Path, capsys: pytest.CaptureFixture
    ) -> None:
        """A cargo-mutants that stopped writing the file must be findable.

        Unknown keeps the run passing, which is right, but silently
        restoring the vacuous pass across every consumer is not.
        """
        inventory = tmp_path / "mutants.out" / "mutants.json"
        assert inventory_queries.read_inventory(inventory).enumerated is None, (
            "a missing inventory is unknown"
        )

        assert capsys.readouterr().out == "", "Inventory queries must not report"
        run_cargo.report_outcome(
            result=run_cargo.MutationResult(code=0, enumerated=None, sharded=False),
            output_dir=str(tmp_path),
            allow_no_mutants=False,
        )
        output = capsys.readouterr().out
        assert "::warning title=Mutation testing::" in output, output
        assert "mutation_cargo_inventory=unreadable" in output, output

    def test_a_readable_inventory_reports_its_own_metric(
        self, tmp_path: Path, capsys: pytest.CaptureFixture
    ) -> None:
        """One bounded outcome per path, so the series can be aggregated."""
        inventory = tmp_path / "mutants.out" / "mutants.json"
        inventory.parent.mkdir(parents=True)
        inventory.write_text("[]", encoding="utf-8")

        assert inventory_queries.read_inventory(inventory).enumerated == 0, "empty"

        assert capsys.readouterr().out == "", "Inventory queries must not report"
        run_cargo.report_outcome(
            result=run_cargo.MutationResult(code=0, enumerated=0, sharded=False),
            output_dir=str(tmp_path),
            allow_no_mutants=True,
        )
        output = capsys.readouterr().out
        assert "mutation_cargo_inventory=readable" in output, output
        assert "::warning" not in output, output
