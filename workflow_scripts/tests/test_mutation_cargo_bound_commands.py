"""Exercise Rustflags replacement with real Plumbum Cargo command bindings.

The native recording fixture observes the launched child's argv and environment.
These tests exercise command composition without invoking Rust or a linker.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import typing as typ

import pytest
from plumbum import local
from plumbum.commands.base import BoundCommand, Pipeline
from plumbum.machines.local import LocalCommand

from workflow_scripts.mutation_cargo_command import cargo_command, prepare_cargo_command
from workflow_scripts.tests.mutation_cargo_fixture import (
    _mapping,
    install_recording_cargo,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

    from plumbum.commands.base import BaseCommand

ARGUMENTS = ["mutants", "--in-place", "--timeout-multiplier", "3"]
OBSERVED = ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "CARGO_HOME", "UNRELATED")


@dataclasses.dataclass(slots=True)
class _Provider:
    """Resolve one prebound Cargo command and the real environment launcher."""

    cargo: BaseCommand
    lookups: list[str] = dataclasses.field(default_factory=list)

    def __getitem__(self, name: str) -> BaseCommand:
        """Retain the provider's command bindings while recording lookup order."""
        self.lookups.append(name)
        if name == "cargo":
            return self.cargo
        assert name == "env", "Override mode must resolve only the env launcher"
        return local["env"]


def _recording_provider(root: Path, shape: str) -> _Provider:
    """Create a recorder with explicit per-command arguments, environment and cwd."""
    bin_dir = root / "bin"
    bin_dir.mkdir()
    install_recording_cargo(bin_dir, OBSERVED)
    recorder = bin_dir / ("cargo_recorder.py" if os.name == "nt" else "cargo")
    work = root / "working directory"
    work.mkdir()
    environment = {
        "RECORD": str(root / "record.json"),
        "FAKE_CARGO_EXIT": "0",
        "RUSTFLAGS": "bound original flags",
        "CARGO_ENCODED_RUSTFLAGS": "bound\x1fencoded",
        "CARGO_HOME": str(root / "bound cargo home"),
        "UNRELATED": "bound unrelated value",
    }
    executable = LocalCommand(sys.executable)
    arguments = [str(recorder), "--provider-argument", "two words", ""]
    if shape == "base-environment":
        executable.env = environment
        executable.cwd = str(work)
        return _Provider(executable[arguments])
    if shape == "environment-before-arguments":
        command = executable.with_env(**environment)[arguments].with_cwd(str(work))
    elif shape == "arguments-before-environment":
        command = executable[arguments].with_env(**environment).with_cwd(str(work))
    else:
        assert shape == "nested-environment", "The binding case must be authored"
        command = (
            executable[arguments]
            .with_env(UNRELATED="inner value", RUSTFLAGS="inner flags")
            .with_cwd(str(root))
            .with_env(**environment)
            .with_cwd(str(work))
        )
    return _Provider(command)


@pytest.mark.parametrize(
    "shape",
    [
        "base-environment",
        "environment-before-arguments",
        "arguments-before-environment",
        "nested-environment",
    ],
)
@pytest.mark.parametrize("replacement", ["", "-D warnings -C opt-level=2", " "])
def test_bound_cargo_retains_arguments_environment_and_working_directory(
    tmp_path: Path, shape: str, replacement: str
) -> None:
    """Observe bound values in a real Cargo recorder with optional replacement.

    Parameters
    ----------
    tmp_path : Path
        Owned recorder, output and working directories.
    shape : str
        Ordering of argument, environment and working-directory bindings.
    replacement : str
        Empty inheritance mode or a literal nonempty override.
    """
    provider = _recording_provider(tmp_path, shape)
    parent_environment = dict(os.environ)
    original_arguments = ARGUMENTS.copy()
    bound = cargo_command(provider, original_arguments, replacement)
    code, stdout, stderr = bound.run(retcode=None)
    assert code == 0, "The preserved Cargo command must execute successfully"
    assert stdout == "", "The native recorder must not emit tool output"
    assert stderr == "", "Valid bindings must not emit diagnostics"
    record = _mapping(json.loads((tmp_path / "record.json").read_text()))
    assert record["argv"] == ["--provider-argument", "two words", "", *ARGUMENTS], (
        "Bound provider arguments must precede caller arguments with exact boundaries"
    )
    expected_environment = {
        "RUSTFLAGS": replacement or "bound original flags",
        "CARGO_HOME": str(tmp_path / "bound cargo home"),
        "UNRELATED": "bound unrelated value",
    }
    if not replacement:
        expected_environment["CARGO_ENCODED_RUSTFLAGS"] = "bound\x1fencoded"
    assert record["env"] == expected_environment, (
        "Only explicit overrides may replace Rustflags and remove encoded flags"
    )
    inventory = tmp_path / "working directory" / "mutants.out" / "mutants.json"
    assert inventory.is_file(), (
        "The preserved working directory must receive Cargo's inventory"
    )
    assert not (tmp_path / "mutants.out").exists(), (
        "An overridden inner working directory must not receive the inventory"
    )
    assert provider.lookups == (["cargo", "env"] if replacement else ["cargo"]), (
        "The injected provider must resolve the environment tool only for an override"
    )
    assert original_arguments == ARGUMENTS, "Binding must not mutate caller argv"
    assert dict(os.environ) == parent_environment, (
        "Launching a bound command must not mutate the parent environment"
    )


def test_compound_command_override_has_an_explicit_contract() -> None:
    """Reject compound overrides and retain their original inheritance binding."""
    pipeline = Pipeline(LocalCommand("/not-executed"), LocalCommand("/also-unused"))
    provider = _Provider(pipeline)
    message = (
        "rustflags override requires a concrete Cargo command with argument, "
        "environment or working-directory bindings"
    )
    with pytest.raises(TypeError, match=r"^rustflags override requires") as raised:
        cargo_command(provider, ARGUMENTS, "-D warnings")
    assert str(raised.value) == message, "Unsupported command shapes need a fixed error"
    direct = cargo_command(provider, ARGUMENTS, "")
    assert isinstance(direct, BoundCommand), "Empty mode must retain direct binding"
    assert direct.cmd is pipeline, "Empty mode must preserve the original command tree"
    assert direct.args == ARGUMENTS, "Empty mode must append the caller arguments"


@pytest.mark.parametrize("shape", ["base-environment", "nested-environment"])
@pytest.mark.parametrize("replacement", ["", "-D warnings"])
def test_preparation_pairs_command_with_effective_working_directory(
    tmp_path: Path, shape: str, replacement: str
) -> None:
    """The prepared command and its inventory context share one lookup.

    Parameters
    ----------
    tmp_path : Path
        Recorder and working directories owned by this test.
    shape : str
        Concrete or nested command working-directory binding.
    replacement : str
        Inherited or overridden Rustflags mode.
    """
    provider = _recording_provider(tmp_path, shape)
    execution = prepare_cargo_command(
        provider, ARGUMENTS, replacement, base_directory=tmp_path
    )
    assert execution.working_directory == tmp_path / "working directory", (
        "Inventory context must use the same outermost cwd as Cargo"
    )
    assert provider.lookups == (["cargo"] if not replacement else ["cargo", "env"]), (
        "Preparing the working directory must not resolve Cargo a second time"
    )
    execution.command.run()
    record = _mapping(
        json.loads((tmp_path / "record.json").read_text(encoding="utf-8"))
    )
    assert (execution.working_directory / "mutants.out" / "mutants.json").is_file(), (
        "The paired command must write inventory in the reported directory"
    )
    assert typ.cast("list[str]", record["argv"])[-len(ARGUMENTS) :] == ARGUMENTS, (
        "Preparation must retain the requested Cargo arguments"
    )


@pytest.mark.parametrize("replacement", ["", "-D warnings"])
def test_relative_binding_uses_the_explicit_preparation_base(
    tmp_path: Path, replacement: str
) -> None:
    """Resolve an outer relative cwd from the supplied absolute base.

    Parameters
    ----------
    tmp_path : Path
        Recorder and absolute context owned by this test.
    replacement : str
        Inherited or overridden flag mode.
    """
    provider = _recording_provider(tmp_path, "nested-environment")
    relative_child = tmp_path / "relative child"
    relative_child.mkdir()
    provider.cargo = provider.cargo.with_cwd("relative child")
    execution = prepare_cargo_command(
        provider, ARGUMENTS, replacement, base_directory=tmp_path
    )
    execution.command.run()
    assert execution.working_directory == relative_child, (
        "The outer relative binding must resolve from the explicit base"
    )
    assert (relative_child / "mutants.out" / "mutants.json").is_file(), (
        "The child must run where the prepared inventory context says it runs"
    )
    assert provider.lookups == (["cargo"] if not replacement else ["cargo", "env"]), (
        "Relative directory selection must not resolve Cargo again"
    )


@pytest.mark.parametrize("replacement", ["", "-D warnings"])
def test_preparation_preserves_concrete_environment_and_outer_precedence(
    tmp_path: Path, replacement: str
) -> None:
    """Keep concrete-only keys while outer environment bindings win conflicts.

    Parameters
    ----------
    tmp_path : Path
        Recorder and bound working directory owned by this test.
    replacement : str
        Inherited or overridden flag mode.
    """
    provider = _recording_provider(tmp_path, "base-environment")
    provider.cargo = provider.cargo.with_env(
        RUSTFLAGS="outer original flags",
        CARGO_ENCODED_RUSTFLAGS="outer\x1fencoded",
        UNRELATED="outer unrelated value",
    )
    execution = prepare_cargo_command(
        provider, ARGUMENTS, replacement, base_directory=tmp_path
    )
    execution.command.run()
    record = _mapping(
        json.loads((tmp_path / "record.json").read_text(encoding="utf-8"))
    )
    observed = _mapping(record["env"])
    expected = {
        "RUSTFLAGS": replacement or "outer original flags",
        "CARGO_HOME": str(tmp_path / "bound cargo home"),
        "UNRELATED": "outer unrelated value",
    }
    if not replacement:
        expected["CARGO_ENCODED_RUSTFLAGS"] = "outer\x1fencoded"
    assert observed == expected, (
        "Concrete keys must survive while outer bindings retain their precedence"
    )
    assert ("CARGO_ENCODED_RUSTFLAGS" in observed) is (not bool(replacement)), (
        "Override mode must remove the encoded variable, not assign an empty value"
    )
