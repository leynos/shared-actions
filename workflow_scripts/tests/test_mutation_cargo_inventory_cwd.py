"""Verify inventory lookup uses the working directory of the Cargo child.

``mutation_run_cargo.main`` executes a recorder through a bound Plumbum command
from ``mutation_cargo_command``. These runner tests complement the command
composition tests in ``test_mutation_cargo_bound_commands`` and keep parent cwd
and environment fixed by using a separate process.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import subprocess
import sys
import textwrap
import typing as typ

import pytest
from plumbum.machines.local import LocalCommand

if typ.TYPE_CHECKING:
    from pathlib import Path


REPOSITORY_ROOT = pathlib.Path(__file__).resolve().parents[2]


@dataclasses.dataclass(frozen=True, slots=True)
class _Case:
    """Describe one Cargo inventory path and command binding shape."""

    name: str
    target_dir: str
    extra_args: tuple[str, ...]
    output_dir: str
    absolute_output: bool = False
    concrete_command: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class _Paths:
    """Hold directories owned by one isolated child-process scenario."""

    parent_cwd: pathlib.Path
    child_cwd: pathlib.Path
    inner_cwd: pathlib.Path
    absolute_output: pathlib.Path
    recorder: pathlib.Path
    lookup_record: pathlib.Path


@dataclasses.dataclass(frozen=True, slots=True)
class _Observation:
    """Define conflicting inventories and the child flag mode."""

    child: list[object]
    parent: list[object]
    rustflags: str
    write_inventory: bool = True
    allow_no_mutants: bool = True


CASES = (
    _Case("default target", ".", (), "."),
    _Case("relative target", "crate", (), "crate"),
    _Case("relative output", ".", ("--output", "artifacts"), "artifacts"),
    _Case("absolute output", ".", (), "absolute", absolute_output=True),
)


def _inventory_path(cwd: pathlib.Path, output_dir: str) -> pathlib.Path:
    """Return the inventory path relative to the selected process cwd."""
    return cwd / output_dir / "mutants.out" / "mutants.json"


def _write_inventory(path: pathlib.Path, count: int) -> None:
    """Create a valid inventory with the requested number of mutants."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([{} for _ in range(count)]), encoding="utf-8")


def _prepare_paths(root: pathlib.Path) -> _Paths:
    """Create distinct parent, inner and effective Cargo directories."""
    paths = _Paths(
        parent_cwd=root / "parent cwd",
        child_cwd=root / "child cwd",
        inner_cwd=root / "inner cwd",
        absolute_output=root / "absolute output",
        recorder=root / "cargo recorder.py",
        lookup_record=root / "lookups.json",
    )
    for directory in (paths.parent_cwd, paths.child_cwd, paths.inner_cwd):
        directory.mkdir()
    return paths


def _recorder_source() -> str:
    """Return a Cargo stand-in that writes the requested inventory in cwd."""
    return textwrap.dedent(
        """\
        import json
        import os
        import pathlib
        import sys

        target = "."
        output = None
        pending = None
        for argument in sys.argv[1:]:
            if pending == "target":
                target = argument
                pending = None
            elif pending == "output":
                output = argument
                pending = None
            elif argument == "--dir":
                pending = "target"
            elif argument == "--output":
                pending = "output"
            elif argument.startswith("--output="):
                output = argument.partition("=")[2]
        directory = pathlib.Path(output or target) / "mutants.out"
        if os.environ["RECORDER_WRITE_INVENTORY"] == "True":
            directory.mkdir(parents=True, exist_ok=True)
            inventory = json.loads(os.environ["RECORDER_INVENTORY"])
            (directory / "mutants.json").write_text(json.dumps(inventory))
        """
    )


def _runner_program(paths: _Paths, case: _Case, observation: _Observation) -> str:
    """Return a child program that invokes the real runner with bound Cargo."""
    extra_args = case.extra_args
    if case.absolute_output:
        extra_args = ("--output", str(paths.absolute_output))
    command_setup = (
        "command.cmd.cwd = child_cwd\ncommand.cmd.env = recorder_environment\n"
        if case.concrete_command
        else "command = command.with_cwd(inner_cwd)\n"
        "command = command.with_env(**recorder_environment)\n"
        "command = command.with_cwd(child_cwd)\n"
    )
    return textwrap.dedent(
        f"""\
        import json
        import pathlib
        import sys
        from plumbum import local
        from plumbum.machines.local import LocalCommand
        from workflow_scripts.mutation_cargo_command import MutantsInvocation
        from workflow_scripts.mutation_run_cargo import main

        child_cwd, inner_cwd = {str(paths.child_cwd)!r}, {str(paths.inner_cwd)!r}
        command = LocalCommand(sys.executable)[{str(paths.recorder)!r}]
        recorder_environment = {{
            "RECORDER_INVENTORY": {json.dumps(observation.child)!r},
            "RECORDER_WRITE_INVENTORY": {str(observation.write_inventory)!r},
        }}
        {textwrap.indent(command_setup.rstrip(), "        ").lstrip()}

        class Provider:
            def __init__(self):
                self.lookups = []

            def __getitem__(self, name):
                self.lookups.append(name)
                if name == "cargo":
                    return command
                assert name == "env", "Only a Rustflags override needs env"
                return local["env"]

        provider = Provider()
        try:
            main(
                invocation=MutantsInvocation(
                    target_dir={case.target_dir!r}, extra_args={extra_args!r}
                ),
                rustflags={observation.rustflags!r},
                allow_no_mutants={observation.allow_no_mutants!r},
                provider=provider,
            )
        finally:
            pathlib.Path({str(paths.lookup_record)!r}).write_text(
                json.dumps(provider.lookups), encoding="utf-8"
            )
        """
    )


def _run_runner(
    root: pathlib.Path,
    case: _Case,
    observation: _Observation,
) -> tuple[subprocess.CompletedProcess[str], list[str], pathlib.Path, pathlib.Path]:
    """Run the real entry point from a parent cwd with a distinct Cargo cwd."""
    paths = _prepare_paths(root)
    paths.recorder.write_text(_recorder_source(), encoding="utf-8")
    output_dir = str(paths.absolute_output) if case.absolute_output else case.output_dir
    child_path = _inventory_path(paths.child_cwd, output_dir)
    parent_output = "." if case.absolute_output else output_dir
    parent_path = _inventory_path(paths.parent_cwd, parent_output)
    _write_inventory(parent_path, len(observation.parent))
    if not case.concrete_command:
        _write_inventory(
            _inventory_path(paths.inner_cwd, parent_output), len(observation.parent)
        )
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part
        for part in (str(REPOSITORY_ROOT), environment.get("PYTHONPATH", ""))
        if part
    )
    arguments = [
        "-c",
        _runner_program(
            paths,
            case,
            observation,
        ),
    ]
    command = LocalCommand(sys.executable)[arguments]
    code, stdout, stderr = command.run(
        retcode=None, cwd=str(paths.parent_cwd), env=environment
    )
    result = subprocess.CompletedProcess(
        args=[sys.executable, *arguments],
        returncode=code,
        stdout=stdout,
        stderr=stderr,
    )
    lookups = json.loads(paths.lookup_record.read_text(encoding="utf-8"))
    return result, lookups, parent_path, child_path


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
@pytest.mark.parametrize(
    "inventories", [([], [{}]), ([{}], [])], ids=["empty", "populated"]
)
@pytest.mark.parametrize(
    "rustflags", ["", "-D warnings"], ids=["inherited", "override"]
)
def test_inventory_uses_bound_child_directory(
    tmp_path: Path,
    case: _Case,
    inventories: tuple[list[object], list[object]],
    rustflags: str,
) -> None:
    """Use the child inventory when parent and nested cwd data disagree.

    Parameters
    ----------
    tmp_path : Path
        Owned parent, inner, child and output directories.
    case : _Case
        Target and output path shape exercised by the child.
    inventories : tuple[list[object], list[object]]
        Child and stale parent inventories whose values deliberately differ.
    rustflags : str
        Empty inherited mode or a non-empty child-only override.
    """
    child_inventory, parent_inventory = inventories
    result, lookups, parent_path, child_path = _run_runner(
        tmp_path, case, _Observation(child_inventory, parent_inventory, rustflags)
    )
    assert result.returncode == 0, f"Runner child failed: {result.stderr}"
    assert "mutation_cargo_inventory=readable" in result.stdout, (
        "The child inventory must be reported as readable"
    )
    outcome = (
        "no mutants found (allowed)" if not child_inventory else "all mutants caught"
    )
    assert f"mutation_cargo_outcome={outcome}" in result.stdout, (
        "The outcome must reflect the effective child inventory"
    )
    assert parent_path != child_path or case.absolute_output, (
        "Relative parent and child inventory paths must be distinct"
    )
    assert lookups == (["cargo"] if not rustflags else ["cargo", "env"]), (
        "Inventory discovery must reuse the resolved Cargo command"
    )


@pytest.mark.parametrize(
    "rustflags", ["", "-D warnings"], ids=["inherited", "override"]
)
def test_inventory_uses_concrete_command_working_directory(
    tmp_path: Path, rustflags: str
) -> None:
    """Honour cwd stored on the concrete command before arguments are bound.

    Parameters
    ----------
    tmp_path : Path
        Owned parent and concrete command directories.
    rustflags : str
        Empty inherited mode or a non-empty child-only override.
    """
    case = _Case("concrete cwd", "crate", (), "crate", concrete_command=True)
    result, lookups, _, child_path = _run_runner(
        tmp_path, case, _Observation([{}], [], rustflags)
    )
    assert result.returncode == 0, f"Runner child failed: {result.stderr}"
    assert child_path.is_file(), "The inventory must follow concrete command cwd"
    assert "mutation_cargo_outcome=all mutants caught" in result.stdout, (
        "The concrete command inventory must determine the result"
    )
    assert lookups == (["cargo"] if not rustflags else ["cargo", "env"]), (
        "Concrete cwd lookup must not resolve Cargo again"
    )


@pytest.mark.parametrize(
    "rustflags", ["", "-D warnings"], ids=["inherited", "override"]
)
def test_empty_child_inventory_fails_when_disallowed(
    tmp_path: Path, rustflags: str
) -> None:
    """Reject empty child data despite a stale populated parent inventory.

    Parameters
    ----------
    tmp_path : Path
        Parent and bound child directories owned by the test.
    rustflags : str
        Empty inherited mode or a non-empty child-only override.
    """
    case = _Case("disallowed empty inventory", ".", (), ".")
    result, lookups, _, _ = _run_runner(
        tmp_path,
        case,
        _Observation([], [{}], rustflags, allow_no_mutants=False),
    )
    assert result.returncode == 1, "A disallowed empty inventory must fail the step"
    assert "mutation_cargo_inventory=readable" in result.stdout, (
        "The empty child inventory must be reported as readable"
    )
    assert "mutation_cargo_outcome=no mutants found" in result.stdout, (
        "The outcome must identify the empty child inventory"
    )
    assert "::error title=Mutation testing::no mutants were found" in result.stdout, (
        "A disallowed empty child inventory must emit an error annotation"
    )
    assert lookups == (["cargo"] if not rustflags else ["cargo", "env"]), (
        "The failure path must not resolve the provider a second time"
    )


@pytest.mark.parametrize(
    "rustflags", ["", "-D warnings"], ids=["inherited", "override"]
)
def test_unreadable_child_inventory_ignores_stale_parent_file(
    tmp_path: Path, rustflags: str
) -> None:
    """Keep unreadable inventory unknown even when stale parent data exists.

    Parameters
    ----------
    tmp_path : Path
        Parent and child directories owned by this test.
    rustflags : str
        Empty inherited mode or a non-empty child-only override.
    """
    case = _Case("missing inventory", ".", ("--output", "artifacts"), "artifacts")
    result, lookups, parent_path, child_path = _run_runner(
        tmp_path,
        case,
        _Observation([], [{}], rustflags, write_inventory=False),
    )
    assert result.returncode == 0, "Unknown inventory must retain the passing policy"
    assert parent_path.is_file(), "A stale parent inventory must exist for the probe"
    assert not child_path.exists(), (
        "The recorder must leave the child inventory unreadable"
    )
    assert "mutation_cargo_inventory=unreadable" in result.stdout, (
        "The stale parent file must not make an unreadable child inventory readable"
    )
    assert lookups == (["cargo"] if not rustflags else ["cargo", "env"]), (
        "Unreadable inventory handling must reuse the resolved Cargo command"
    )
