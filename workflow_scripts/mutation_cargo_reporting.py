"""Render mutation inventory and outcome observations at the reporting edge.

``mutation_run_cargo`` owns execution and the exit boundary. It passes a final
meaning from the pure ``mutation_cargo_outcome`` decision to ``render_outcome``.
This module preserves GitHub annotations and ordered output events without
acquiring inventory or reclassifying the execution facts.
"""

from __future__ import annotations

import pathlib
import typing as typ

if __package__:
    from .github_commands import escape_data
    from .mutation_cargo_inventory import MUTANT_INVENTORY, InventoryFailure
    from .mutation_cargo_outcome import NO_MUTANTS
    from .output import emit, fail
else:
    import github_commands
    import mutation_cargo_inventory
    import mutation_cargo_outcome
    from output import emit, fail

    escape_data = github_commands.escape_data
    MUTANT_INVENTORY = mutation_cargo_inventory.MUTANT_INVENTORY
    InventoryFailure = mutation_cargo_inventory.InventoryFailure
    NO_MUTANTS = mutation_cargo_outcome.NO_MUTANTS


if typ.TYPE_CHECKING:
    from .mutation_cargo_inventory import InventoryRead
    from .mutation_cargo_outcome import MutationResult


def render_outcome(
    *,
    result: MutationResult,
    output_dir: str,
    meaning: str,
    inventory: InventoryRead | None = None,
) -> None:
    """Render a completed decision without selecting policy or raising exits.

    Parameters
    ----------
    result : MutationResult
        Execution facts with an explicitly acquired count or unknown state.
    output_dir : str
        Resolved inventory directory used in the existing warning diagnostic.
    meaning : str
        Final human-readable outcome selected by ``decide_outcome``.
    inventory : InventoryRead | None
        Structured observation whose bounded failure reason may be reported.

    Examples
    --------
    ``render_outcome(result=MutationResult(2, None, False), output_dir=".",
    meaning="missed mutants")`` emits the exit and outcome events.
    """
    emit("mutation_cargo_exit_code", result.code)
    if result.code == 0:
        _report_inventory(result.enumerated, output_dir, inventory)
        _report_empty_run(meaning)
    emit("mutation_cargo_outcome", meaning)


def _unreadable_inventory(
    inventory: pathlib.Path, failure: InventoryFailure | None = None
) -> None:
    """Announce an inventory that could not be read."""
    # Unknown keeps the run passing, which is right, but it must not do
    # so quietly: a cargo-mutants that stopped writing this file would
    # otherwise restore the vacuous pass across every consumer at once,
    # with nothing in the log to say so.
    reason = (
        f" [reason={failure.value}]" if isinstance(failure, InventoryFailure) else ""
    )
    path = escape_data(str(inventory))
    print(
        f"::warning title=Mutation testing::the mutant inventory at "
        f"{path} could not be read, so an empty run cannot be told "
        f"from a full one{reason}"
    )
    emit("mutation_cargo_inventory", "unreadable")


def _report_inventory(
    enumerated: int | None, output_dir: str, inventory: InventoryRead | None
) -> None:
    """Emit the existing inventory event after execution has acquired its value."""
    if enumerated is None:
        path = (
            inventory.path
            if inventory is not None
            else pathlib.Path(output_dir) / MUTANT_INVENTORY
        )
        failure = inventory.failure if inventory is not None else None
        _unreadable_inventory(path, failure)
    else:
        emit("mutation_cargo_inventory", "readable")


def _report_empty_run(meaning: str) -> None:
    """Render the empty-run annotation chosen by the outcome decision."""
    if meaning == f"{NO_MUTANTS} (allowed)":
        print(
            "::notice title=Mutation testing::no mutants were found, "
            "which this caller has declared expected"
        )
    elif meaning == NO_MUTANTS:
        print(
            "::error title=Mutation testing::no mutants were found, so this run "
            "proved nothing; widen the filters, or set allow-no-mutants: true if "
            "an empty run is expected here"
        )


def report_command(arguments: list[str]) -> None:
    """Report the Cargo argument boundary without flag contents.

    Parameters
    ----------
    arguments : list[str]
        Constructed arguments before validating the Rustflags replacement.

    Examples
    --------
    ``report_command(["mutants"])`` reports the Cargo command event.
    """
    emit("mutation_cargo_command", ["cargo", *arguments])


def report_rustflags_mode(rustflags: str) -> None:
    """Report only whether the child inherits or replaces Rustflags.

    Parameters
    ----------
    rustflags : str
        Replacement used solely to select its bounded mode value.

    Examples
    --------
    ``report_rustflags_mode("")`` reports inherited mode without flag contents.
    """
    emit("mutation_cargo_rustflags_mode", "override" if rustflags else "inherited")


def report_preparation_failure(message: str) -> typ.NoReturn:
    """Preserve the validation error boundary before process execution.

    Parameters
    ----------
    message : str
        Authored validation diagnostic, without flag contents.

    Raises
    ------
    SystemExit
        Status 1 after the existing invalid-mode and validation error events.
    """
    emit("mutation_cargo_rustflags_mode", "invalid")
    fail(message)


def report_missing_command() -> typ.NoReturn:
    """Report missing executable lookup without exposing its search path.

    Raises
    ------
    SystemExit
        Status 1 with a bounded authored diagnostic, before child execution.

    Examples
    --------
    ``report_missing_command()`` emits an error and exits with status 1.
    """
    fail("required executable could not be found")
