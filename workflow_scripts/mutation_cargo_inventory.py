"""Read cargo-mutants inventories with explicit failure observations.

``mutation_run_cargo`` resolves the inventory directory from its prepared Cargo
execution and passes the concrete path to ``read_inventory``. The reader returns
structured observations without annotations. ``mutation_cargo_reporting`` owns
the established unknown-inventory warning. The runner re-exports
``read_inventory_count_or_unknown``, which collapses failed reads to ``None``.
"""

from __future__ import annotations

import dataclasses
import enum
import json
import pathlib
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

MUTANT_INVENTORY = pathlib.Path("mutants.out") / "mutants.json"


class InventoryFailure(enum.StrEnum):
    """Explain why a mutation inventory has no trustworthy count."""

    MISSING = "missing"
    UNREADABLE = "unreadable"
    MALFORMED = "malformed"
    NON_LIST = "non-list"


@dataclasses.dataclass(frozen=True, slots=True)
class InventoryRead:
    """Record an inventory count or its explicit acquisition failure.

    Attributes
    ----------
    path : pathlib.Path
        Exact inventory file supplied to the reader.
    enumerated : int | None
        JSON array length, including zero, or ``None`` on failure.
    failure : InventoryFailure | None
        Missing, unreadable, malformed or non-list reason, when present.
    detail : str
        Original failure diagnostic, or an explanation of the invalid shape.

    Examples
    --------
    ``InventoryRead(path, 0)`` describes a readable empty inventory.
    """

    path: pathlib.Path
    enumerated: int | None
    failure: InventoryFailure | None = None
    detail: str = ""


def _read_text(path: pathlib.Path) -> str:
    """Read one explicitly supplied inventory file as UTF-8."""
    return path.read_text(encoding="utf-8")


def read_inventory(
    inventory: pathlib.Path, *, reader: cabc.Callable[[pathlib.Path], str] = _read_text
) -> InventoryRead:
    """Acquire an inventory while retaining its unknown-state failure reason.

    Parameters
    ----------
    inventory : pathlib.Path
        Explicit file path, already resolved against the Cargo working directory.
    reader : collections.abc.Callable[[pathlib.Path], str]
        Injectable text reader. The default reads UTF-8 from the supplied path.

    Returns
    -------
    InventoryRead
        Silent count or a missing, unreadable, malformed or non-list observation.

    Examples
    --------
    ``read_inventory(path, reader=lambda _: "[]").enumerated`` returns zero.
    """
    try:
        content = reader(inventory)
    except FileNotFoundError as error:
        return InventoryRead(inventory, None, InventoryFailure.MISSING, str(error))
    except (OSError, UnicodeError) as error:
        return InventoryRead(inventory, None, InventoryFailure.UNREADABLE, str(error))
    try:
        listed = json.loads(content)
    except ValueError as error:
        return InventoryRead(inventory, None, InventoryFailure.MALFORMED, str(error))
    if not isinstance(listed, list):
        return InventoryRead(
            inventory, None, InventoryFailure.NON_LIST, "inventory must be a JSON list"
        )
    return InventoryRead(inventory, len(listed))


def read_inventory_count_or_unknown(output_dir: str) -> int | None:
    """Read the inventory from disk and collapse every failure to unknown.

    Parameters
    ----------
    output_dir : str
        Directory containing ``mutants.out``.

    Returns
    -------
    int | None
        Count, or ``None`` for unknown inventory. Use ``read_inventory`` when
        the acquisition reason or injectable reader is required.

    Examples
    --------
    ``read_inventory_count_or_unknown("run")`` reads the inventory from disk.
    Use ``read_inventory`` when its failure reason must remain observable.
    """
    return read_inventory(pathlib.Path(output_dir) / MUTANT_INVENTORY).enumerated


def acquire_inventory(code: int, output_dir: str) -> InventoryRead | None:
    """Acquire the explicit inventory observation only after a successful tool exit.

    Parameters
    ----------
    code : int
        Completed Cargo-mutants status.
    output_dir : str
        Inventory directory already anchored to the actual child cwd.

    Returns
    -------
    InventoryRead | None
        Read observation, or ``None`` when the tool did not exit successfully.

    Examples
    --------
    ``acquire_inventory(2, "run")`` skips the file read and returns ``None``.
    """
    return (
        read_inventory(pathlib.Path(output_dir) / MUTANT_INVENTORY)
        if code == 0
        else None
    )


def resolve_output_dir(target_dir: str, arguments: cabc.Sequence[str]) -> str:
    """Find where cargo-mutants will write ``mutants.out``.

    It writes beside the crate by default, but ``--output`` moves it, and
    a caller can pass that through ``extra-args``. Reading the default
    location regardless would find nothing, report the inventory as
    unknown, and hand the empty run back its clean pass.

    Parameters
    ----------
    target_dir : str
        The crate directory the run mutated.
    arguments : cabc.Sequence[str]
        The full argument list handed to cargo.

    Returns
    -------
    str
        The directory that will contain ``mutants.out``. The last
        ``--output`` wins, as it does for cargo-mutants itself.
    """
    output: str | None = None
    pending = False
    for argument in arguments:
        if pending:
            output = argument
            pending = False
        elif argument == "--output":
            pending = True
        elif argument.startswith("--output="):
            output = argument.partition("=")[2]
    return output if output is not None else target_dir
