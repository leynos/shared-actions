"""Exercise injected Cargo execution and bounded executable lookup errors.

The recording provider exercises the full Rustflags command path. Missing-tool
cases prove Plumbum failures never leak their search path or launch a child.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import typing as typ

import pytest
from plumbum import local
from plumbum.commands import CommandNotFound
from plumbum.machines.local import LocalCommand

from workflow_scripts import mutation_cargo_command as command
from workflow_scripts import mutation_run_cargo as runner
from workflow_scripts.tests.mutation_cargo_fixture import (
    _mapping,
    install_recording_cargo,
)

if typ.TYPE_CHECKING:
    import pathlib

    from plumbum.commands.base import BaseCommand

OBSERVED = (
    "RUSTFLAGS",
    "CARGO_ENCODED_RUSTFLAGS",
    "RUSTC_WRAPPER",
    "RUSTDOC",
    "CARGO_TARGET_DIR",
    "CARGO_HOME",
    "RUSTUP_TOOLCHAIN",
    "UNRELATED",
)


@dataclasses.dataclass(slots=True)
class _RecordingProvider:
    """Resolve authored Plumbum children while recording requested tool names."""

    cargo: BaseCommand
    lookups: list[str] = dataclasses.field(default_factory=list)

    def __getitem__(self, name: str) -> BaseCommand:
        """Return the recorder or real Plumbum environment command."""
        self.lookups.append(name)
        if name == "cargo":
            return self.cargo
        assert name == "env", "Only a Rustflags override needs env"
        return local["env"]


class _MissingProvider:
    """Return an executable or fail its lookup with Plumbum's real exception."""

    def __init__(self, missing: str, cargo: BaseCommand) -> None:
        """Select the failed name and retain a recorder for the other lookup."""
        self.missing = missing
        self.cargo = cargo
        self.lookups: list[str] = []

    def __getitem__(self, name: str) -> BaseCommand:
        """Raise Plumbum's error for the requested missing executable."""
        self.lookups.append(name)
        if name == self.missing:
            raise CommandNotFound(name, ["secret-path-entry"])
        if name == "cargo":
            return self.cargo
        assert name == "env", "Only a Rustflags override needs env"
        return local["env"]


def test_runner_preserves_the_injected_command_provider(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Execute a real recorder through the injected Plumbum provider.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Isolated executable, child cwd, inventory and observations.
    capsys : pytest.CaptureFixture[str]
        Captures the runner's command and outcome events.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    install_recording_cargo(bin_dir, OBSERVED)
    cargo = _recording_command(tmp_path, bin_dir)
    working_directory = tmp_path / "child cwd"
    working_directory.mkdir()
    provider = _RecordingProvider(cargo)
    context = command.CargoContext(provider, working_directory)
    inherited = dict(os.environ)

    runner.main(rustflags="-D warnings", provider=context)

    output = capsys.readouterr().out
    record = _runner_record(tmp_path)
    expected_environment = _expected_environment(tmp_path)
    assert record["argv"] == [
        "mutants",
        "--in-place",
        "--timeout-multiplier",
        "3",
    ], "The runner must preserve default argument ordering through injection"
    assert record["env"] == expected_environment, (
        "The literal override must remove encoded flags and preserve other values"
    )
    assert provider.lookups == ["cargo", "env"], (
        "Preparation and execution must reuse the injected provider lookups"
    )
    assert output.splitlines() == [
        (
            'mutation_cargo_command=["cargo", "mutants", "--in-place", '
            '"--timeout-multiplier", "3"]'
        ),
        "mutation_cargo_rustflags_mode=override",
        "mutation_cargo_exit_code=0",
        "mutation_cargo_inventory=readable",
        "mutation_cargo_outcome=all mutants caught",
    ], "The real reporting edge must preserve its ordered events"
    assert "mutation_cargo_rustflags_mode=override" in output, (
        "The report must expose only the selected replacement mode"
    )
    assert "mutation_cargo_exit_code=0" in output, (
        "The command exit status must precede inventory reporting"
    )
    assert "mutation_cargo_inventory=readable" in output, (
        "The runner must report the recorder's inventory"
    )
    assert "mutation_cargo_outcome=all mutants caught" in output, (
        "The real outcome decision must run after child execution"
    )
    assert "-D warnings" not in output, "Literal replacement flags must not leak"
    assert (working_directory / "mutants.out" / "mutants.json").is_file(), (
        "The injected child must execute with the supplied Cargo context"
    )
    assert not (tmp_path / "mutants.out").exists(), (
        "The child inventory must not be written against the parent's cwd"
    )
    assert dict(os.environ) == inherited, (
        "Child flag replacement must not change the parent process environment"
    )


def _recording_command(root: pathlib.Path, bin_dir: pathlib.Path) -> BaseCommand:
    """Bind deterministic Rustflags and recorder paths to the fake Cargo."""
    cargo_name = "cargo.cmd" if os.name == "nt" else "cargo"
    recorder = "cargo_recorder.py" if os.name == "nt" else cargo_name
    environment = {
        "RECORD": str(root / "record.json"),
        "FAKE_CARGO_EXIT": "0",
        "RUSTFLAGS": "parent flags",
        "CARGO_ENCODED_RUSTFLAGS": "parent encoded flags",
        "RUSTC_WRAPPER": "sentinel wrapper",
        "RUSTDOC": "sentinel rustdoc",
        "CARGO_TARGET_DIR": str(root / "target"),
        "CARGO_HOME": str(root / "cargo home"),
        "RUSTUP_TOOLCHAIN": "sentinel toolchain",
        "UNRELATED": "preserved",
    }
    return LocalCommand(sys.executable)[str(bin_dir / recorder)].with_env(**environment)


def _runner_record(root: pathlib.Path) -> dict[str, object]:
    """Read the fake Cargo's structured argv and environment observation."""
    record_path = root / "record.json"
    return _mapping(json.loads(record_path.read_text(encoding="utf-8")))


def _expected_environment(root: pathlib.Path) -> dict[str, str]:
    """Describe the child-only override and all authored inherited values."""
    return {
        "RUSTFLAGS": "-D warnings",
        "RUSTC_WRAPPER": "sentinel wrapper",
        "RUSTDOC": "sentinel rustdoc",
        "CARGO_TARGET_DIR": str(root / "target"),
        "CARGO_HOME": str(root / "cargo home"),
        "RUSTUP_TOOLCHAIN": "sentinel toolchain",
        "UNRELATED": "preserved",
    }


@pytest.mark.parametrize(
    ("missing", "rustflags"),
    [("cargo", ""), ("cargo", "-D warnings"), ("env", "-D warnings")],
    ids=["cargo-inherited", "cargo-override", "env-override"],
)
def test_missing_executable_has_bounded_error_without_child_execution(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    missing: str,
    rustflags: str,
) -> None:
    """Report missing executable lookup without leaking exception details.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Isolated directory checked for any child output or inventory.
    capsys : pytest.CaptureFixture[str]
        Captures the bounded workflow error emitted by ``main``.
    missing : str
        Cargo itself, or the environment launcher required by override mode.
    rustflags : str
        Empty inherited mode or a literal replacement that requires ``env``.
    """
    record_path = tmp_path / "must-not-exist.json"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    install_recording_cargo(bin_dir, OBSERVED)
    cargo_name = "cargo.cmd" if os.name == "nt" else "cargo"
    recorder = "cargo_recorder.py" if os.name == "nt" else cargo_name
    cargo = LocalCommand(sys.executable)[str(bin_dir / recorder)].with_env(
        RECORD=str(record_path), FAKE_CARGO_EXIT="0"
    )
    provider = _MissingProvider(missing, cargo)
    context = command.CargoContext(provider, tmp_path)

    with pytest.raises(SystemExit) as raised:
        runner.main(rustflags=rustflags, provider=context)

    captured = capsys.readouterr()
    assert raised.value.code == 1, "A missing required tool must fail the step"
    assert captured.err == (
        "automerge_status=error\n"
        "automerge_error=required executable could not be found\n"
    ), "Only the bounded authored lookup failure may reach stderr"
    assert captured.out.endswith(
        'mutation_cargo_command=["cargo", "mutants", '
        '"--in-place", "--timeout-multiplier", "3"]\n'
    ), "Failure must preserve the command event but not report a mode or outcome"
    assert "secret-path-entry" not in captured.out + captured.err, (
        "Plumbum PATH details must not reach logs"
    )
    assert "mutation_cargo_rustflags_mode=" not in captured.out, (
        "A missing executable is not a Rustflags validation failure"
    )
    expected_lookups = ["cargo"] if missing == "cargo" else ["cargo", "env"]
    assert provider.lookups == expected_lookups, (
        "Lookup must stop at the missing executable"
    )
    assert not record_path.exists(), "A failed lookup must not launch its command"
    assert not (tmp_path / "mutants.out").exists(), (
        "A failed lookup must not acquire an inventory"
    )
