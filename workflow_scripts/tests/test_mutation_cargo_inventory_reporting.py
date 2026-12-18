"""Verify explicit inventory failures reach safe, ordered user warnings.

``mutation_run_cargo.report_outcome`` passes the ``InventoryRead`` observation
from ``mutation_cargo_inventory`` to ``mutation_cargo_reporting``. These cases
check bounded categories and private reader details. Runner cases create real
inventories through a Python child command.
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import sys
import typing as typ

import pytest
from plumbum import local
from plumbum.machines.local import LocalCommand

from workflow_scripts import mutation_run_cargo
from workflow_scripts.mutation_cargo_command import CargoContext, MutantsInvocation
from workflow_scripts.mutation_cargo_inventory import InventoryFailure, InventoryRead

if typ.TYPE_CHECKING:
    from plumbum.commands.base import BaseCommand


@dataclasses.dataclass(frozen=True, slots=True)
class _FailureCase:
    """Define one retained failure label and private reader diagnostic."""

    failure: InventoryFailure
    detail: str


FAILURES = tuple(
    _FailureCase(failure, "::error title=leak::private%detail\r\nnext line")
    for failure in InventoryFailure
)


@dataclasses.dataclass(frozen=True, slots=True)
class _RunCase:
    """Select child inventory content and its public warning category."""

    name: str
    content: str | None
    failure: InventoryFailure


RUN_CASES = (
    _RunCase("missing", None, InventoryFailure.MISSING),
    _RunCase("malformed", "not json", InventoryFailure.MALFORMED),
    _RunCase("non-list", '{"total": 0}', InventoryFailure.NON_LIST),
)


@dataclasses.dataclass(slots=True)
class _Provider:
    """Return one real Python command while recording executable resolution."""

    cargo: BaseCommand
    lookups: list[str] = dataclasses.field(default_factory=list)

    def __getitem__(self, name: str) -> BaseCommand:
        """Supply the authored child and reject unexpected tool lookups."""
        self.lookups.append(name)
        assert name == "cargo", "Inherited flags need no environment command"
        return self.cargo


def _python_inventory_child(content: str | None) -> BaseCommand:
    """Build a compiler-free Python child that writes the selected inventory."""
    code = "import pathlib; "
    if content is not None:
        code += (
            "pathlib.Path('mutants.out').mkdir(exist_ok=True); "
            f"pathlib.Path('mutants.out/mutants.json').write_text({content!r})"
        )
    else:
        code += "pass"
    return LocalCommand(sys.executable)["-c", code]


@pytest.mark.parametrize("case", FAILURES, ids=lambda item: item.failure.value)
def test_report_warns_with_reason_without_detail(
    case: _FailureCase,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keep warning category bounded and preserve existing event order.

    Parameters
    ----------
    case : _FailureCase
        Failure label and deliberately unsafe private reader detail.
    capsys : pytest.CaptureFixture[str]
        Captured output used to verify warning escaping and silence of detail.
    """
    inventory_path = pathlib.Path("inventory%literal\r\n::notice injected")
    observation = InventoryRead(inventory_path, None, case.failure, case.detail)

    mutation_run_cargo.report_outcome(
        result=mutation_run_cargo.MutationResult(
            code=0, enumerated=None, sharded=False
        ),
        output_dir="unused",
        allow_no_mutants=False,
        inventory=observation,
    )

    output = capsys.readouterr().out
    escaped_path = "inventory%25literal%0D%0A::notice injected"
    assert output.splitlines() == [
        "mutation_cargo_exit_code=0",
        (
            "::warning title=Mutation testing::the mutant inventory at "
            f"{escaped_path} could not be read, so an empty run cannot be told "
            f"from a full one [reason={case.failure.value}]"
        ),
        "mutation_cargo_inventory=unreadable",
        "mutation_cargo_outcome=all mutants caught",
    ], "Failure reason, escaped path and established event order must be stable"
    assert case.detail not in output, "Raw reader detail must never reach user output"
    assert output.count("\n") == 4, (
        "Path control characters must not inject output lines"
    )


@pytest.mark.parametrize("case", RUN_CASES, ids=lambda item: item.name)
def test_main_reports_actual_inventory_failure(
    tmp_path: pathlib.Path,
    case: _RunCase,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Carry a filesystem acquisition reason through the real runner boundary.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Explicit child cwd containing the generated inventory, when any.
    case : _RunCase
        Missing, malformed or non-list inventory created by the child.
    capsys : pytest.CaptureFixture[str]
        Captured runner events and warning.
    """
    provider = _Provider(_python_inventory_child(case.content))
    environment = dict(os.environ)
    original_directory = str(local.cwd)

    mutation_run_cargo.main(
        invocation=MutantsInvocation(),
        provider=CargoContext(provider, tmp_path),
    )

    output = capsys.readouterr().out
    assert f"[reason={case.failure.value}]" in output, (
        "The report must carry the actual filesystem failure category"
    )
    assert "mutation_cargo_inventory=unreadable" in output, (
        "Unknown inventory must retain the existing unreadable metric"
    )
    assert "mutation_cargo_outcome=all mutants caught" in output, (
        "Unknown inventory keeps the established nonempty-run policy"
    )
    assert provider.lookups == ["cargo"], "Inventory reporting must reuse Cargo lookup"
    assert dict(os.environ) == environment, (
        "The runner must not mutate parent environment"
    )
    assert str(local.cwd) == original_directory, "The runner must not change parent cwd"
