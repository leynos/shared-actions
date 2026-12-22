"""Build one library the way a new resolver-2 workspace would."""

from __future__ import annotations

import dataclasses as dc
import json
import os
import typing as typ

from fc_graph import (
    check_graph,
    compiler_failures,
    offenders,
    resolved_packages,
)
from fc_manifest import AS_CONSUMER, CONTROL, write_consumer
from fc_model import FIRST_AWARE_CARGO, version_tuple
from fc_toolchain import clean_environment, run

if typ.TYPE_CHECKING:
    from pathlib import Path

    from fc_manifest import Subject
    from fc_model import Json, Selection
    from fc_toolchain import Cargo

# No target selection: the consumer has one target, and selecting it by name
# would switch Cargo's own unused-dependency lint off.
_BUILD = ("rustc", "--locked", "--message-format=json")
# A canary that never names the library must fail. Cargo before 1.100 leaves
# that to the compiler lint, set here on the canary alone.
_LINT = ("--", "-D", "unused_crate_dependencies")


@dc.dataclass(frozen=True)
class Cargos:
    """The Cargos a check uses.

    `floor` resolves and builds. `control` resolves the resolver-3 comparison,
    and differs only when the floor predates rust-version-aware resolution.
    """

    floor: Cargo
    control: Cargo


@dc.dataclass(frozen=True)
class Cell:
    """One library with one of its feature selections."""

    subject: Subject
    selection: Selection


@dc.dataclass(frozen=True)
class Consumer:
    """A resolved consumer workspace, ready to build."""

    directory: Path
    graph: Json
    floor: str


def resolve(cargo: Cargo, directory: Path) -> Json | str:
    """Lock the consumer and return its graph, or Cargo's error text."""
    for arguments in (
        ("generate-lockfile",),
        ("metadata", "--format-version", "1", "--locked"),
    ):
        result = cargo(directory, *arguments)
        if result.returncode != 0:
            return result.stderr.strip()[-3000:]
    return json.loads(result.stdout)


def _run_canary(cargo: Cargo, consumer: Consumer) -> Json | None:
    """Run the built canary and describe a failure."""
    suffix = ".exe" if os.name == "nt" else ""
    binary = consumer.directory / "target" / "debug" / f"canary{suffix}"
    env = clean_environment(os.environ, cargo.cargo_home, cargo.toolchain)
    ran = run([str(binary)], consumer.directory, env)
    if ran.returncode == 0:
        return None
    return {
        "stage": "run",
        "floor": consumer.floor,
        "message": f"canary exited {ran.returncode}: {ran.stderr.strip()[-2000:]}",
    }


def build(cargo: Cargo, consumer: Consumer, *, execute: bool) -> Json | None:
    """Build the canary, run it if asked, and describe any failure."""
    result = cargo(consumer.directory, *_BUILD, *_LINT)
    if result.returncode != 0:
        return {
            "stage": "build",
            "floor": consumer.floor,
            "too_new": offenders(consumer.graph, consumer.floor),
            "rejected": compiler_failures(consumer.graph, result.stdout),
            "message": result.stderr.strip()[-3000:],
        }
    return _run_canary(cargo, consumer) if execute else None


def _control(cargos: Cargos, directory: Path, cell: Cell, *, build_it: bool) -> Json:
    """Resolve, and on request build, the same consumer with resolver 3."""
    write_consumer(directory, cell.subject, cell.selection, CONTROL)
    graph = resolve(cargos.control, directory)
    if isinstance(graph, str):
        return {"resolved": False, "message": graph, "built": False}
    floor = cell.subject.floor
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


def _judge(cargo: Cargo, directory: Path, cell: Cell, report: Json) -> Json | None:
    """Resolve and build the consumer, recording what it resolved."""
    graph = resolve(cargo, directory)
    if isinstance(graph, str):
        return {"stage": "resolve", "message": graph}
    report["packages"] = resolved_packages(graph)
    report["substitutions"] = [
        p for p in report["packages"] if p["name"] in cell.subject.release
    ]
    if problems := check_graph(graph, cell.subject):
        return {"stage": "substitution", "message": "; ".join(problems)}
    consumer = Consumer(directory, graph, cell.subject.floor)
    return build(cargo, consumer, execute=cell.selection.run)


def check_selection(cargos: Cargos, work: Path, cell: Cell) -> Json:
    """Check one feature selection and report it with its resolver-3 control."""
    directory = work / "consumer"
    write_consumer(directory, cell.subject, cell.selection, AS_CONSUMER)
    selection = cell.selection
    report: Json = {
        "name": selection.name,
        "features": list(selection.features),
        "default_features": selection.default_features,
        "run": selection.run,
        "toolchain": cargos.floor.toolchain.version,
        "packages": [],
        "substitutions": [],
    }
    failure = _judge(cargos.floor, directory, cell, report)
    report["control"] = _control(
        cargos, work / "control", cell, build_it=failure is not None
    )
    report["failure"] = failure
    report["verdict"] = "pass" if failure is None else "fail"
    return report


def needs_newer_control(floor: str) -> bool:
    """Return whether the floor's Cargo cannot resolve the resolver-3 control."""
    return version_tuple(floor) < FIRST_AWARE_CARGO
