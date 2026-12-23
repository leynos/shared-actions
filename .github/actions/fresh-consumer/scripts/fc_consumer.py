"""Build one library the way a new resolver-2 workspace would."""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from fc_graph import check_graph, compiler_failures, offenders, resolved_packages
from fc_manifest import AS_CONSUMER, CONTROL, write_consumer
from fc_metadata import compiler_errors, graph_record
from fc_model import FIRST_AWARE_CARGO, FreshConsumerError, version_tuple

if typ.TYPE_CHECKING:
    from pathlib import Path

    from fc_manifest import Subject
    from fc_model import Json, Selection
    from fc_records import Graph
    from fc_toolchain import Cargo

# No target selection: the consumer has one target, and selecting it by name
# would switch Cargo's own unused-dependency lint off.
_BUILD = ("rustc", "--locked", "--message-format=json")
# A canary that never names the library must fail. Cargo before 1.100 leaves
# that to the compiler lint, forbidden so that the canary cannot allow it.
_LINT = ("--", "-F", "unused_crate_dependencies")
# Cargo gives a binary the loader paths its libraries need.
_RUN = ("run", "--locked", "--quiet")


@dc.dataclass(frozen=True)
class Cargos:
    """The Cargos a check uses.

    Attributes
    ----------
    floor:
        Resolves and builds.
    control:
        Resolves the resolver-3 comparison. It differs only when the floor
        predates rust-version-aware resolution.
    """

    floor: Cargo
    control: Cargo


@dc.dataclass(frozen=True)
class Cell:
    """One library with one of its feature selections.

    Attributes
    ----------
    subject:
        The library.
    selection:
        The features.
    """

    subject: Subject
    selection: Selection


@dc.dataclass(frozen=True)
class Consumer:
    """A resolved consumer workspace, ready to build.

    Attributes
    ----------
    directory:
        The workspace.
    graph:
        What it resolved.
    floor:
        The library's `rust-version`.
    """

    directory: Path
    graph: Graph
    floor: str


def resolve(cargo: Cargo, directory: Path) -> Graph | str:
    """Lock the consumer and read its graph.

    Parameters
    ----------
    cargo:
        The Cargo that resolves.
    directory:
        The consumer workspace; a lockfile is written in it.

    Returns
    -------
    Graph | str
        The graph, or Cargo's error text when it cannot resolve.

    Raises
    ------
    FreshConsumerError
        If Cargo cannot be run.
    """
    for arguments in (
        ("generate-lockfile",),
        ("metadata", "--format-version", "1", "--locked"),
    ):
        result = cargo(directory, *arguments)
        if result.returncode != 0:
            return result.stderr.strip()[-3000:]
    return graph_record(result.stdout)


def _run_canary(cargo: Cargo, consumer: Consumer) -> Json | None:
    """Run the built canary and describe a failure."""
    ran = cargo(consumer.directory, *_RUN)
    if ran.returncode == 0:
        return None
    return {
        "stage": "run",
        "floor": consumer.floor,
        "message": f"canary exited {ran.returncode}: {ran.stderr.strip()[-2000:]}",
    }


def build(cargo: Cargo, consumer: Consumer, *, execute: bool) -> Json | None:
    """Build the canary, and run it if asked.

    Parameters
    ----------
    cargo:
        The floor's Cargo.
    consumer:
        The resolved workspace.
    execute:
        Whether to run what was built.

    Returns
    -------
    Json | None
        ``None`` on success, else the failed stage and what caused it.

    Raises
    ------
    FreshConsumerError
        If Cargo cannot be run.
    """
    result = cargo(consumer.directory, *_BUILD, *_LINT)
    if result.returncode != 0:
        return {
            "stage": "build",
            "floor": consumer.floor,
            "too_new": offenders(consumer.graph, consumer.floor),
            "rejected": compiler_failures(
                consumer.graph, compiler_errors(result.stdout)
            ),
            "message": result.stderr.strip()[-3000:],
        }
    return _run_canary(cargo, consumer) if execute else None


def _control(cargos: Cargos, directory: Path, cell: Cell, *, build_it: bool) -> Json:
    """Resolve, and on request build, the same consumer with resolver 3."""
    write_consumer(directory, cell.subject, cell.selection, CONTROL)
    floor = cell.subject.floor
    match resolve(cargos.control, directory):
        case str() as message:
            return {"resolved": False, "message": message, "built": False}
        case graph:
            report = {
                "resolved": True,
                "packages": resolved_packages(graph),
                "too_new": offenders(graph, floor),
                "built": build_it,
            }
    if build_it:
        consumer = Consumer(directory, graph, floor)
        report["failure"] = build(cargos.floor, consumer, execute=False)
    return report


def _diagnose(cargos: Cargos, directory: Path, cell: Cell, *, build_it: bool) -> Json:
    """Report the control, whose own failure never changes the verdict."""
    try:
        return _control(cargos, directory, cell, build_it=build_it)
    except FreshConsumerError as error:
        return {"resolved": False, "message": str(error), "built": False}


@dc.dataclass(frozen=True)
class _Outcome:
    """What resolving and building one consumer showed."""

    failure: Json | None
    packages: tuple[Json, ...] = ()


def _judge(cargo: Cargo, directory: Path, cell: Cell) -> _Outcome:
    """Resolve and build the consumer."""
    match resolve(cargo, directory):
        case str() as message:
            return _Outcome({"stage": "resolve", "message": message})
        case graph:
            packages = tuple(resolved_packages(graph))
    if problems := check_graph(graph, cell.subject):
        message = "; ".join(problems)
        return _Outcome({"stage": "substitution", "message": message}, packages)
    consumer = Consumer(directory, graph, cell.subject.floor)
    return _Outcome(build(cargo, consumer, execute=cell.selection.run), packages)


def check_selection(cargos: Cargos, work: Path, cell: Cell) -> Json:
    """Check one feature selection with its resolver-3 control.

    Parameters
    ----------
    cargos:
        The Cargos to use.
    work:
        An empty directory for the two consumers.
    cell:
        The library and selection.

    Returns
    -------
    Json
        The selection's entry in the report.

    Raises
    ------
    FreshConsumerError
        If the consumer cannot be written or the floor's Cargo cannot be run.
    """
    directory = work / "consumer"
    selection = cell.selection
    write_consumer(directory, cell.subject, selection, AS_CONSUMER)
    outcome = _judge(cargos.floor, directory, cell)
    failed = outcome.failure is not None
    return {
        "name": selection.name,
        "features": list(selection.features),
        "default_features": selection.default_features,
        "run": selection.run,
        "toolchain": cargos.floor.toolchain.version,
        "packages": list(outcome.packages),
        "substitutions": [
            p for p in outcome.packages if p["name"] in cell.subject.release
        ],
        "control": _diagnose(cargos, work / "control", cell, build_it=failed),
        "failure": outcome.failure,
        "verdict": "fail" if failed else "pass",
    }


def needs_newer_control(floor: str) -> bool:
    """Return whether the floor's Cargo cannot resolve the resolver-3 control.

    Parameters
    ----------
    floor:
        The library's `rust-version`.

    Returns
    -------
    bool
        Whether the floor predates rust-version-aware resolution.
    """
    return version_tuple(floor) < FIRST_AWARE_CARGO
