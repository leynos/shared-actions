#!/usr/bin/env -S uv run python
# /// script
# requires-python = ">=3.13"
# dependencies = ["cyclopts>=3.24,<4.0", "plumbum>=1.8,<3.0"]
# ///

"""Run cargo-mutants with the informational exit-code contract.

``mutation_cargo_invocation`` supplies framework-independent target values.
``mutation_cargo_command`` encodes those values and prepares Cargo commands.
``mutation_cargo_cli`` binds workflow CLI/environment inputs to ``main``.
``mutation_cargo_inventory`` acquires explicit observations and
``mutation_cargo_reporting`` renders the pure ``mutation_cargo_outcome`` decision.
Python callers use the grouped ``MutantsInvocation`` and command-provider APIs.

Invokes ``cargo mutants`` for one target of the mutation-testing matrix,
scoped to the given files (or unscoped for full runs, optionally as one
shard of many), and maps the tool's exit code onto the workflow contract:
missed mutants and timeouts are informative outcomes, not failures.

Exit-code contract (from the cargo-mutants handbook)
----------------------------------------------------
``0``
    Success; every viable mutant was caught.
``2`` / ``3``
    Missed mutants / timeouts — the workflow's deliverable, treated as
    success here.
``1`` / ``4`` / ``70``
    Usage error / failing baseline / internal error — genuine faults that
    fail the step, as does any other unexpected code.

The empty run
-------------
cargo-mutants exits ``0`` both when every mutant was caught and when it
found no mutants at all, so a lane whose filters match nothing reports a
clean pass on an empty run. Four consumers were doing exactly that. This
script separates the two by reading the mutant inventory cargo-mutants
writes to ``mutants.out/mutants.json``: an empty inventory is reported as
``no-mutants`` and fails the step unless ``INPUT_ALLOW_NO_MUTANTS`` says
the caller expects it.

A sharded run is exempt. Sharding splits the inventory after enumeration,
so a shard with nothing to do is ordinary when the project has fewer
mutants than shards, and failing it would be a false alarm. The vacuous
passes all came from unsharded scoped runs, which is what this catches.

Environment Variables
---------------------
INPUT_DIR : str, optional
    Crate directory to mutate (``--dir``). Default: ``.`` (root).
INPUT_FILES : str, optional
    Space-separated file paths relative to ``INPUT_DIR``; each becomes a
    ``--file`` argument. Empty means a full run.
INPUT_SHARD : int, optional
    Zero-based shard index. Default: ``0``.
INPUT_SHARD_COUNT : int, optional
    Total shard count; values above 1 add ``--shard k/N``. Default: ``1``.
INPUT_TIMEOUT_MULTIPLIER : str, optional
    Per-mutant timeout multiplier. Default: ``3``.
INPUT_EXCLUDE_GLOBS : str, optional
    Comma-separated globs passed as repeated ``--exclude`` arguments.
INPUT_EXTRA_ARGS : str, optional
    Extra arguments appended verbatim (shell-lexed), e.g.
    ``--all-features`` so feature-gated tests run.
INPUT_RUSTFLAGS : str, optional
    Nonempty literal replacement; removes encoded Rustflags in the child only.
INPUT_ALLOW_NO_MUTANTS : str, optional
    ``true`` to accept a run that found no mutants. Default: ``false``.

Usage
-----
As a workflow step::

    - run: uv run --script workflow_scripts/mutation_run_cargo.py
      env:
        INPUT_FILES: ${{ matrix.files }}
"""

from __future__ import annotations

import pathlib
import typing as typ

from plumbum import local
from plumbum.commands import CommandNotFound
from plumbum.commands.processes import ProcessExecutionError

if __package__:
    from .mutation_cargo_cli import create_app
    from .mutation_cargo_cli import register_cli as register_cli
    from .mutation_cargo_command import (
        CargoContext,
        MutantsInvocation,
        build_arguments,
        default_working_directory,
        execute_cargo_command,
        prepare_cargo_command,
    )
    from .mutation_cargo_command import (
        CommandProvider as CommandProvider,
    )
    from .mutation_cargo_command import cargo_command as cargo_command
    from .mutation_cargo_inventory import (
        MUTANT_INVENTORY as MUTANT_INVENTORY,
    )
    from .mutation_cargo_inventory import acquire_inventory
    from .mutation_cargo_inventory import (
        read_inventory_count_or_unknown as read_inventory_count_or_unknown,
    )
    from .mutation_cargo_inventory import resolve_output_dir as resolve_output_dir
    from .mutation_cargo_outcome import (
        EXIT_CODE_MEANINGS as EXIT_CODE_MEANINGS,
    )
    from .mutation_cargo_outcome import (
        INFORMATIVE_EXIT_CODES as INFORMATIVE_EXIT_CODES,
    )
    from .mutation_cargo_outcome import (
        NO_MUTANTS as NO_MUTANTS,
    )
    from .mutation_cargo_outcome import (
        MutationResult as MutationResult,
    )
    from .mutation_cargo_outcome import (
        classify_empty_run as classify_empty_run,
    )
    from .mutation_cargo_outcome import (
        decide_outcome as decide_outcome,
    )
    from .mutation_cargo_outcome import (
        interpret_exit_code as interpret_exit_code,
    )
    from .mutation_cargo_outcome import (
        require_allowance as require_allowance,
    )
    from .mutation_cargo_reach import listing_arguments, unreached_files, whole_tree
    from .mutation_cargo_reporting import (
        render_outcome,
        report_command,
        report_missing_command,
        report_preparation_failure,
        report_rustflags_mode,
    )
else:
    from mutation_cargo_cli import create_app
    from mutation_cargo_cli import register_cli as register_cli
    from mutation_cargo_command import (
        CargoContext,
        MutantsInvocation,
        build_arguments,
        default_working_directory,
        execute_cargo_command,
        prepare_cargo_command,
    )
    from mutation_cargo_command import (
        CommandProvider as CommandProvider,
    )
    from mutation_cargo_command import cargo_command as cargo_command
    from mutation_cargo_inventory import (
        MUTANT_INVENTORY as MUTANT_INVENTORY,
    )
    from mutation_cargo_inventory import acquire_inventory
    from mutation_cargo_inventory import (
        read_inventory_count_or_unknown as read_inventory_count_or_unknown,
    )
    from mutation_cargo_inventory import resolve_output_dir as resolve_output_dir
    from mutation_cargo_outcome import (
        EXIT_CODE_MEANINGS as EXIT_CODE_MEANINGS,
    )
    from mutation_cargo_outcome import (
        INFORMATIVE_EXIT_CODES as INFORMATIVE_EXIT_CODES,
    )
    from mutation_cargo_outcome import (
        NO_MUTANTS as NO_MUTANTS,
    )
    from mutation_cargo_outcome import (
        MutationResult as MutationResult,
    )
    from mutation_cargo_outcome import (
        classify_empty_run as classify_empty_run,
    )
    from mutation_cargo_outcome import (
        decide_outcome as decide_outcome,
    )
    from mutation_cargo_outcome import (
        interpret_exit_code as interpret_exit_code,
    )
    from mutation_cargo_outcome import (
        require_allowance as require_allowance,
    )
    from mutation_cargo_reach import listing_arguments, unreached_files, whole_tree
    from mutation_cargo_reporting import (
        render_outcome,
        report_command,
        report_missing_command,
        report_preparation_failure,
        report_rustflags_mode,
    )


if typ.TYPE_CHECKING:
    from .mutation_cargo_command import CargoExecution
    from .mutation_cargo_inventory import InventoryRead


def report_outcome(
    *,
    result: MutationResult,
    output_dir: str,
    allow_no_mutants: bool,
    inventory: InventoryRead | None = None,
) -> None:
    """Report an explicit decision and fail the step when it is a fault.

    Parameters
    ----------
    result : MutationResult
        Completed execution facts; inventory acquisition has already finished.
    output_dir : str
        Inventory directory, used only in unreadable-inventory diagnostics.
    allow_no_mutants : bool
        Whether the caller accepts an empty unsharded run.
    inventory : InventoryRead | None
        Optional acquired observation, preserving its bounded failure reason.

    Raises
    ------
    TypeError
        If ``allow_no_mutants`` is not a Boolean.
    SystemExit
        With the tool's code on a genuine fault, or 1 for an unapproved empty run.

    Examples
    --------
    ``report_outcome(result=MutationResult(2, None, False), output_dir=".",
    allow_no_mutants=False)`` reports missed mutants and returns successfully.
    """
    success, meaning = decide_outcome(result, allow_no_mutants=allow_no_mutants)
    render_outcome(
        result=result, output_dir=output_dir, meaning=meaning, inventory=inventory
    )
    if not success:
        raise SystemExit(result.code or 1)


def _run_invocation(
    invocation: MutantsInvocation,
    *,
    rustflags: str,
    allow_no_mutants: bool,
    context: CargoContext,
) -> None:
    """Coordinate the explicit preparation, execution, acquisition and report edges."""
    arguments = build_arguments(invocation)
    report_command(arguments)
    execution = _prepare_invocation(
        context.provider, arguments, rustflags, context.working_directory
    )
    report_rustflags_mode(rustflags)
    output_dir = str(
        execution.working_directory
        / resolve_output_dir(invocation.target_dir, arguments)
    )
    code = execute_cargo_command(execution)
    inventory = acquire_inventory(code, output_dir)
    enumerated = inventory.enumerated if inventory is not None else None
    scoped_and_empty = (
        enumerated == 0
        and bool(invocation.files)
        and invocation.shard_count == 1
        and not allow_no_mutants
    )
    if scoped_and_empty and _nothing_to_mutate(invocation, rustflags, context):
        allow_no_mutants = True
        _mark_nothing_to_mutate(pathlib.Path(output_dir))
    report_outcome(
        result=MutationResult(
            code=code, enumerated=enumerated, sharded=invocation.shard_count > 1
        ),
        output_dir=output_dir,
        allow_no_mutants=allow_no_mutants,
        inventory=inventory,
    )


#: The marker the summary job looks for in a shard's report.
NOTHING_TO_MUTATE = "nothing-to-mutate"


def _mark_nothing_to_mutate(output_dir: pathlib.Path) -> None:
    """Tell the summary job, through the shard's report, that zero is expected."""
    report = output_dir / "mutants.out"
    report.mkdir(parents=True, exist_ok=True)
    (report / NOTHING_TO_MUTATE).write_text("", encoding="utf-8")


def _nothing_to_mutate(
    invocation: MutantsInvocation, rustflags: str, context: CargoContext
) -> bool:
    """Say whether an empty scoped run is expected, by listing the whole tree."""
    execution = _prepare_invocation(
        context.provider,
        listing_arguments(build_arguments(whole_tree(invocation))),
        rustflags,
        context.working_directory,
    )
    root = execution.working_directory / invocation.target_dir
    try:
        with local.cwd(execution.working_directory):
            unreached = unreached_files(root, invocation, execution.command())
    except (ProcessExecutionError, OSError, ValueError) as error:
        print(f"::warning::could not list the whole tree: {error}")
        return False
    if unreached:
        print(
            "::error::the filters never reach the package of "
            f"{', '.join(unreached)}; widen them, or add --workspace to extra-args"
        )
        return False
    print(
        "::notice::the changed files hold nothing to mutate; "
        "the filters do reach their packages"
    )
    return True


def _prepare_invocation(
    provider: CommandProvider,
    arguments: list[str],
    rustflags: str,
    base_directory: pathlib.Path,
) -> CargoExecution:
    """Prepare the command or report its authored validation failure."""
    try:
        return prepare_cargo_command(
            provider, arguments, rustflags, base_directory=base_directory
        )
    except CommandNotFound:
        report_missing_command()
    except ValueError as error:
        report_preparation_failure(str(error))


#: Frozen scalar target defaults are safe to share across CLI invocations.
_DEFAULT_INVOCATION: typ.Final = MutantsInvocation()


def main(
    *,
    invocation: MutantsInvocation = _DEFAULT_INVOCATION,
    rustflags: str = "",
    allow_no_mutants: bool = False,
    provider: CommandProvider | CargoContext = local,
) -> None:
    """Run cargo-mutants for one matrix target.

    Python callers can use ``main(invocation=MutantsInvocation(files=("src/lib.rs",)))``
    to mutate that file; command-line options remain flat.

    Parameters
    ----------
    invocation : MutantsInvocation
        Explicit target settings, independent of CLI or environment bindings.
    rustflags : str
        Nonempty literal replacement for the Cargo child; empty inherits flags.
    allow_no_mutants : bool
        ``True`` to accept a run that enumerated no mutants.
    provider : CommandProvider | CargoContext
        Plain executable lookup dependency, defaulting to Plumbum's ``local``.
        A ``CargoContext`` pairs lookup with an explicit absolute fallback cwd.
        Plain providers capture the default Plumbum directory once.

    Raises
    ------
    TypeError
        If ``allow_no_mutants`` is not a Boolean.
    SystemExit
        Exits with the tool's code when it signals a genuine fault
        (anything outside ``{0, 2, 3}``), with 1 on invalid inputs or missing
        executables, and
        with 1 when an unsharded run enumerated no mutants and the caller
        did not opt in to that.
    """
    require_allowance(allow_no_mutants)
    context = (
        provider
        if isinstance(provider, CargoContext)
        else CargoContext(provider, default_working_directory())
    )
    _run_invocation(
        invocation,
        rustflags=rustflags,
        allow_no_mutants=allow_no_mutants,
        context=context,
    )


# Direct callers import this registered App, so the adapter factory owns setup.
app = create_app(main)


if __name__ == "__main__":
    app()
