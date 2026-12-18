"""Prove explicit runner directories control Cargo and inventory lookup.

``mutation_run_cargo.main`` prepares ``mutation_cargo_command`` children.
Recorders compare actual cwd and inventory with the caller's stale directory.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import sys
import textwrap
import typing as typ

import pytest
from plumbum.machines.local import LocalCommand

from workflow_scripts.mutation_cargo_command import CargoContext
from workflow_scripts.mutation_run_cargo import main

if typ.TYPE_CHECKING:
    from pathlib import Path


REPOSITORY_ROOT = pathlib.Path(__file__).resolve().parents[2]


@dataclasses.dataclass(frozen=True, slots=True)
class _Scenario:
    """Keep the parent, fallback, binding and observation paths distinct."""

    parent_cwd: pathlib.Path
    fallback_cwd: pathlib.Path
    bound_cwd: pathlib.Path | None
    stale_cwd: pathlib.Path
    recorder: pathlib.Path
    child_cwd_record: pathlib.Path
    child_flags_record: pathlib.Path
    lookups_record: pathlib.Path


class _LookupProbe:
    """Record any provider access made before working-directory validation."""

    def __init__(self) -> None:
        """Start with no executable lookups."""
        self.lookups: list[str] = []

    def __getitem__(self, name: str) -> typ.NoReturn:
        """Record the unexpected lookup and stop the test at that boundary."""
        self.lookups.append(name)
        message = "Invalid working directories must fail before lookup"
        raise AssertionError(message)


def _write_inventory(path: pathlib.Path, inventory: list[object]) -> None:
    """Write a valid stale inventory to the directory that should lose."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(inventory), encoding="utf-8")


def _recorder_source() -> str:
    """Return a Cargo stand-in that records its cwd and writes its inventory."""
    return textwrap.dedent(
        """\
        import json
        import os
        import pathlib

        pathlib.Path(os.environ["RECORDER_CWD_RECORD"]).write_text(
            str(pathlib.Path.cwd()), encoding="utf-8"
        )
        pathlib.Path(os.environ["RECORDER_FLAGS_RECORD"]).write_text(
            json.dumps({
                "RUSTFLAGS": os.environ.get("RUSTFLAGS"),
                "CARGO_ENCODED_RUSTFLAGS": os.environ.get(
                    "CARGO_ENCODED_RUSTFLAGS"
                ),
                "encoded_present": "CARGO_ENCODED_RUSTFLAGS" in os.environ,
            }),
            encoding="utf-8",
        )
        inventory_path = pathlib.Path("mutants.out") / "mutants.json"
        inventory_path.parent.mkdir(parents=True, exist_ok=True)
        inventory_path.write_text(
            os.environ["RECORDER_INVENTORY"], encoding="utf-8"
        )
        """
    )


def _runner_program(
    scenario: _Scenario, inventory: list[object], rustflags: str
) -> str:
    """Build a child that calls main without changing its own cwd or env."""
    recorder_environment = {
        "RECORDER_CWD_RECORD": str(scenario.child_cwd_record),
        "RECORDER_FLAGS_RECORD": str(scenario.child_flags_record),
        "RECORDER_INVENTORY": json.dumps(inventory),
    }
    binding = (
        f"command = command.with_cwd({str(scenario.bound_cwd)!r})"
        if scenario.bound_cwd is not None
        else ""
    )
    return textwrap.dedent(
        f"""\
        import json
        import pathlib
        import sys
        from plumbum import local
        from plumbum.machines.local import LocalCommand
        from workflow_scripts.mutation_cargo_command import (
            CargoContext, MutantsInvocation,
        )
        from workflow_scripts.mutation_run_cargo import main

        command = LocalCommand(sys.executable)[{str(scenario.recorder)!r}]
        command = command.with_env(**{recorder_environment!r})
        {binding}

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
                invocation=MutantsInvocation(),
                rustflags={rustflags!r},
                allow_no_mutants=True,
                provider=CargoContext(
                    provider, pathlib.Path({str(scenario.fallback_cwd)!r})
                ),
            )
        finally:
            pathlib.Path({str(scenario.lookups_record)!r}).write_text(
                json.dumps(provider.lookups), encoding="utf-8"
            )
        """
    )


def _run_scenario(
    scenario: _Scenario, inventory: list[object], rustflags: str
) -> tuple[int, str, str, list[str]]:
    """Run the recorder from a conflicting parent directory with explicit env."""
    for directory in {
        scenario.parent_cwd,
        scenario.fallback_cwd,
        scenario.stale_cwd,
    }:
        directory.mkdir(parents=True, exist_ok=True)
    scenario.recorder.write_text(_recorder_source(), encoding="utf-8")
    stale_inventory = [{}] if not inventory else []
    _write_inventory(
        scenario.stale_cwd / "mutants.out" / "mutants.json", stale_inventory
    )

    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part
        for part in (str(REPOSITORY_ROOT), environment.get("PYTHONPATH", ""))
        if part
    )
    environment["RUSTFLAGS"] = "inherited flags"
    environment["CARGO_ENCODED_RUSTFLAGS"] = "encoded inherited flags"
    program = _runner_program(scenario, inventory, rustflags)
    command = LocalCommand(sys.executable)["-c", program]
    code, stdout, stderr = command.run(
        retcode=None, cwd=str(scenario.parent_cwd), env=environment
    )
    lookups = json.loads(scenario.lookups_record.read_text(encoding="utf-8"))
    return code, stdout, stderr, lookups


def test_relative_working_directory_fails_before_provider_lookup() -> None:
    """Reject an ambiguous fallback before resolving any executable."""
    provider = _LookupProbe()

    with pytest.raises(ValueError, match="working_directory must be absolute"):
        main(provider=CargoContext(provider, pathlib.Path("relative")))

    assert provider.lookups == [], "Invalid context must fail before tool lookup"


@pytest.mark.parametrize("inventory", [[], [{}]], ids=["empty", "populated"])
@pytest.mark.parametrize(
    "rustflags", ["", "-D warnings"], ids=["inherited", "override"]
)
def test_explicit_fallback_controls_unbound_cargo_and_inventory(
    tmp_path: Path, inventory: list[object], rustflags: str
) -> None:
    """Use the explicit fallback for execution and relative inventory lookup.

    Parameters
    ----------
    tmp_path : Path
        Isolated parent, Cargo, recorder and inventory paths.
    inventory : list[object]
        Inventory the Cargo recorder writes in its actual working directory.
    rustflags : str
        Empty inherited mode or a child-only replacement.
    """
    parent_cwd = tmp_path / "invocation cwd"
    fallback_cwd = tmp_path / "selected Cargo cwd"
    scenario = _Scenario(
        parent_cwd=parent_cwd,
        fallback_cwd=fallback_cwd,
        bound_cwd=None,
        stale_cwd=parent_cwd,
        recorder=tmp_path / "cargo recorder.py",
        child_cwd_record=tmp_path / "recorder cwd.txt",
        child_flags_record=tmp_path / "recorder flags.json",
        lookups_record=tmp_path / "lookups.json",
    )
    parent_cwd.mkdir()
    fallback_cwd.mkdir()
    parent_process_cwd = pathlib.Path.cwd()
    parent_environment = dict(os.environ)

    code, stdout, stderr, lookups = _run_scenario(scenario, inventory, rustflags)

    outcome = "no mutants found (allowed)" if not inventory else "all mutants caught"
    child_inventory = fallback_cwd / "mutants.out" / "mutants.json"
    stale_inventory = parent_cwd / "mutants.out" / "mutants.json"
    assert code == 0, f"The Cargo runner must pass: {stderr}"
    assert stderr == "", "Valid child bindings must not emit diagnostics"
    assert f"mutation_cargo_outcome={outcome}" in stdout, (
        "The report must use inventory from the explicit fallback directory"
    )
    assert pathlib.Path(scenario.child_cwd_record.read_text()) == fallback_cwd, (
        "An unbound Cargo command must execute in the explicit fallback directory"
    )
    assert json.loads(child_inventory.read_text()) == inventory, (
        "The Cargo child must write its inventory in the selected directory"
    )
    assert json.loads(stale_inventory.read_text()) == ([{}] if not inventory else []), (
        "The conflicting parent inventory must remain stale"
    )
    child_flags = json.loads(scenario.child_flags_record.read_text())
    expected_flags = {
        "RUSTFLAGS": rustflags or "inherited flags",
        "CARGO_ENCODED_RUSTFLAGS": None if rustflags else "encoded inherited flags",
        "encoded_present": not bool(rustflags),
    }
    assert child_flags == expected_flags, (
        "The child must inherit or replace flags without changing cwd selection"
    )
    assert lookups == (["cargo"] if not rustflags else ["cargo", "env"]), (
        "Inventory preparation must reuse one Cargo lookup"
    )
    assert pathlib.Path.cwd() == parent_process_cwd, (
        "Running the child must not change the test process directory"
    )
    assert dict(os.environ) == parent_environment, (
        "Running the child must not mutate the test process environment"
    )


def test_bound_cargo_directory_precedes_explicit_fallback(tmp_path: Path) -> None:
    """Prefer the command's absolute cwd over the supplied fallback.

    Parameters
    ----------
    tmp_path : Path
        Isolated parent, fallback, bound Cargo and inventory paths.
    """
    parent_cwd = tmp_path / "invocation cwd"
    fallback_cwd = tmp_path / "fallback Cargo cwd"
    bound_cwd = tmp_path / "bound Cargo cwd"
    scenario = _Scenario(
        parent_cwd=parent_cwd,
        fallback_cwd=fallback_cwd,
        bound_cwd=bound_cwd,
        stale_cwd=fallback_cwd,
        recorder=tmp_path / "cargo recorder.py",
        child_cwd_record=tmp_path / "recorder cwd.txt",
        child_flags_record=tmp_path / "recorder flags.json",
        lookups_record=tmp_path / "lookups.json",
    )
    for directory in (parent_cwd, fallback_cwd, bound_cwd):
        directory.mkdir()

    code, stdout, stderr, lookups = _run_scenario(scenario, [{}], "")

    assert code == 0, f"The Cargo runner must pass: {stderr}"
    assert stderr == "", "Valid command bindings must not emit diagnostics"
    assert "mutation_cargo_outcome=all mutants caught" in stdout, (
        "Inventory reporting must follow the command's bound cwd"
    )
    assert pathlib.Path(scenario.child_cwd_record.read_text()) == bound_cwd, (
        "An absolute provider cwd must take precedence over the fallback"
    )
    assert json.loads((bound_cwd / "mutants.out" / "mutants.json").read_text()) == [
        {}
    ], "The bound Cargo child must write in its own directory"
    assert (
        json.loads((fallback_cwd / "mutants.out" / "mutants.json").read_text()) == []
    ), "The stale explicit fallback inventory must not affect the result"
    assert lookups == ["cargo"], "Bound cwd inspection must not look Cargo up twice"


def _install_empty_cargo(root: Path) -> tuple[Path, Path]:
    """Install a local Cargo stand-in that records its selected flags."""
    bin_dir = root / "bin"
    bin_dir.mkdir()
    recorder = bin_dir / "cargo recorder.py"
    recorder.write_text(
        textwrap.dedent(
            """\
            import json
            import os
            import pathlib

            inventory = pathlib.Path("mutants.out") / "mutants.json"
            inventory.parent.mkdir(parents=True, exist_ok=True)
            inventory.write_text("[]", encoding="utf-8")
            pathlib.Path(os.environ["RECORDER_FLAGS_RECORD"]).write_text(
                json.dumps({
                    "RUSTFLAGS": os.environ.get("RUSTFLAGS"),
                    "CARGO_ENCODED_RUSTFLAGS": os.environ.get(
                        "CARGO_ENCODED_RUSTFLAGS"
                    ),
                    "encoded_present": "CARGO_ENCODED_RUSTFLAGS" in os.environ,
                }),
                encoding="utf-8",
            )
            """
        ),
        encoding="utf-8",
    )
    cargo = bin_dir / ("cargo.cmd" if os.name == "nt" else "cargo")
    if os.name == "nt":
        cargo.write_text(f'@"{sys.executable}" "{recorder}" %*\n', encoding="utf-8")
    else:
        cargo.write_text(f"#!{sys.executable}\n" + recorder.read_text(encoding="utf-8"))
        cargo.chmod(0o700)
    return bin_dir, root / "child flags.json"


def test_cli_empty_inventory_with_rustflags_reports_allowed_outcome(
    tmp_path: Path,
) -> None:
    """Keep the allowed empty-run outcome visible through the env CLI boundary.

    Parameters
    ----------
    tmp_path : Path
        Isolated child cwd, Cargo executable, inventory and observations.
    """
    bin_dir, flags_record = _install_empty_cargo(tmp_path)
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("INPUT_")
    }
    environment.update(
        {
            "PATH": os.pathsep.join((str(bin_dir), environment.get("PATH", ""))),
            "PYTHONPATH": str(REPOSITORY_ROOT),
            "INPUT_ALLOW_NO_MUTANTS": "true",
            "INPUT_RUSTFLAGS": "-D warnings",
            "CARGO_ENCODED_RUSTFLAGS": "encoded CLI inherited flags",
            "RECORDER_FLAGS_RECORD": str(flags_record),
        }
    )
    parent_environment = dict(os.environ)
    parent_process_cwd = pathlib.Path.cwd()
    command = LocalCommand(sys.executable)["-m", "workflow_scripts.mutation_run_cargo"]

    code, stdout, stderr = command.run(retcode=None, cwd=str(tmp_path), env=environment)

    assert code == 0, f"The expected empty run must pass: {stderr}"
    assert stderr == "", "The informational empty-run outcome stays on stdout"
    assert "mutation_cargo_rustflags_mode=override" in stdout, (
        "INPUT_RUSTFLAGS must reach the Cargo runner"
    )
    assert "mutation_cargo_outcome=no mutants found (allowed)" in stdout, (
        "The CLI must report its explicitly allowed empty inventory"
    )
    assert json.loads(flags_record.read_text(encoding="utf-8")) == {
        "RUSTFLAGS": "-D warnings",
        "CARGO_ENCODED_RUSTFLAGS": None,
        "encoded_present": False,
    }, "The Cargo child must receive only the requested Rustflags replacement"
    assert pathlib.Path.cwd() == parent_process_cwd, (
        "The CLI subprocess must not change its caller's current directory"
    )
    assert dict(os.environ) == parent_environment, (
        "The CLI subprocess must not mutate its caller's environment"
    )
