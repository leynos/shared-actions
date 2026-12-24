"""Check literal Rustflags replacement through the mutation runner's Cargo child.

The native ``mutation_cargo_fixture`` launcher observes child arguments and
flags for ``mutation_run_cargo`` and ``mutation_cargo_command``. Direct
Python cases retain grouped entrypoint and Rustflags validation.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import subprocess
import sys

import pytest
from plumbum import local

from workflow_scripts import mutation_cargo_command as command
from workflow_scripts.tests.mutation_cargo_fixture import (
    _mapping,
    install_recording_cargo,
)

ROOT = pathlib.Path(__file__).resolve().parents[2]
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


@dataclasses.dataclass(frozen=True)
class _Child:
    """Paths for a fresh recording-child fixture."""

    root: pathlib.Path
    bin_dir: pathlib.Path

    def run(
        self,
        values: dict[str, str],
        *,
        as_module: bool = False,
        arguments: tuple[str, ...] = (),
    ) -> tuple[int, str, str]:
        """Launch the actual helper with a complete, explicit child environment."""
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("INPUT_") and key not in OBSERVED
        }
        environment.update(
            {
                "PATH": str(self.bin_dir) + os.pathsep + environment.get("PATH", ""),
                "PYTHONPATH": str(ROOT),
                "RECORD": str(self.root / "record.json"),
                "FAKE_CARGO_EXIT": "0",
            }
        )
        environment.update(values)
        entry = (
            ["-m", "workflow_scripts.mutation_run_cargo"]
            if as_module
            else [str(ROOT / "workflow_scripts/mutation_run_cargo.py")]
        )
        with subprocess.Popen(  # noqa: S603 - fixed test helper and argv.
            [sys.executable, *entry, *arguments],
            env=environment,
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as process:
            stdout, stderr = process.communicate()
            return process.returncode, stdout, stderr

    def record(self) -> dict[str, object]:
        """Read only the fake Cargo's safe observation fields."""
        return _mapping(json.loads((self.root / "record.json").read_text()))


@pytest.fixture
def child(tmp_path: pathlib.Path) -> _Child:
    """Install a recording Cargo that never compiles or contacts the network."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    install_recording_cargo(bin_dir, OBSERVED)
    return _Child(tmp_path, bin_dir)


class TestChildFlags:
    """Replacement is opt-in and reaches the actual child, without shell parsing."""

    @pytest.mark.parametrize("replacement", [None, ""])
    def test_default_preserves_both_flag_variables(
        self, child: _Child, replacement: str | None
    ) -> None:
        """Existing encoded flags retain their value and precedence by default."""
        values = {
            "RUSTFLAGS": "-C opt-level=2",
            "CARGO_ENCODED_RUSTFLAGS": "-C\x1fdebuginfo=1",
        }
        if replacement is not None:
            values["INPUT_RUSTFLAGS"] = replacement
        code, stdout, stderr = child.run(values)
        assert code == 0, stderr
        assert "mutation_cargo_rustflags_mode=inherited\n" in stdout, (
            "Default flag inheritance must be observable without printing flag values"
        )
        assert values["RUSTFLAGS"] not in stdout + stderr, (
            "Inherited flag contents must not leak into runner events"
        )
        assert values["CARGO_ENCODED_RUSTFLAGS"] not in stdout + stderr, (
            "Inherited encoded flag contents must not leak into runner events"
        )
        assert child.record()["env"] == {
            key: value for key, value in values.items() if key in OBSERVED
        }, "An omitted or empty replacement must preserve both inherited flag variables"

    @pytest.mark.parametrize("encoded", [None, "", "-Z\x1fcodegen-backend=cranelift"])
    @pytest.mark.parametrize(
        "replacement",
        [
            "-D warnings",
            "-D warnings -C opt-level=2",
            "   ",
            "'; $(touch sentinel) `touch sentinel` $",
        ],
    )
    def test_selected_override_removes_encoded_and_preserves_other_environment(
        self, child: _Child, encoded: str | None, replacement: str
    ) -> None:
        """Encoded removal is observable even when its inherited value was empty."""
        preserved = child.root / "preserved"
        values = {
            "INPUT_RUSTFLAGS": replacement,
            "RUSTFLAGS": "-Z old",
            "RUSTC_WRAPPER": str(preserved / "wrapper"),
            "RUSTDOC": str(preserved / "rustdoc"),
            "CARGO_TARGET_DIR": str(preserved / "target"),
            "CARGO_HOME": str(preserved / "cache"),
            "RUSTUP_TOOLCHAIN": "preserved-toolchain",
            "UNRELATED": "preserved",
        }
        if encoded is not None:
            values["CARGO_ENCODED_RUSTFLAGS"] = encoded
        code, stdout, stderr = child.run(values)
        assert "mutation_cargo_rustflags_mode=override\n" in stdout, (
            "A literal replacement must report only the selected mode"
        )
        assert replacement not in stdout + stderr, (
            "Replacement flag contents must not leak into runner events"
        )
        assert code == 0, "Literal override must complete successfully"
        expected = {key: value for key, value in values.items() if key in OBSERVED}
        expected.pop("CARGO_ENCODED_RUSTFLAGS", None)
        expected["RUSTFLAGS"] = replacement
        assert child.record()["env"] == expected, (
            "Override must remove encoded flags and preserve all unrelated "
            "child environment values"
        )
        assert not (child.root / "sentinel").exists(), (
            "Literal flags must never execute shell substitution"
        )

    @pytest.mark.parametrize("replacement", ["-D warnings\n-C opt-level=2", "x\ry"])
    def test_multiline_input_fails_before_cargo(
        self, child: _Child, replacement: str
    ) -> None:
        """An invalid environment value produces a useful diagnostic without a run."""
        code, stdout, stderr = child.run({"INPUT_RUSTFLAGS": replacement})
        assert "mutation_cargo_rustflags_mode=invalid\n" in stdout, (
            "Rejected flags must report invalid mode"
        )
        assert replacement not in stdout + stderr, (
            "Rejected flag contents must not leak into runner events"
        )
        assert code == 1, "Multiline flags must fail with the input-error exit code"
        assert "rustflags must be a single line without CR, LF or NUL" in stderr, (
            "Invalid flags must explain the single-line constraint"
        )
        assert not (child.root / "record.json").exists(), (
            "Invalid flags must be rejected before Cargo is launched"
        )

    def test_nul_is_rejected_before_tool_resolution(self) -> None:
        """NUL cannot cross an OS environment boundary, so validate it directly."""
        with pytest.raises(ValueError, match="single line without CR, LF or NUL"):
            command.cargo_command(local, ["mutants"], "x\0y")


class TestInvocationCompatibility:
    """The flag boundary leaves argument order, entrypoints and reporting intact."""

    @pytest.mark.parametrize("as_module", [False, True])
    @pytest.mark.parametrize(
        ("tool_exit", "expected"), [(0, 0), (2, 0), (3, 0), (1, 1), (4, 4), (70, 70)]
    )
    def test_arguments_and_exit_classification(
        self, child: _Child, *, as_module: bool, tool_exit: int, expected: int
    ) -> None:
        """Both entrypoints preserve the full Cargo argv and informative outcomes."""
        values = {
            "INPUT_RUSTFLAGS": "-D warnings",
            "INPUT_DIR": "crate",
            "INPUT_FILES": " src/a.rs  src/b.rs ",
            "INPUT_SHARD": "1",
            "INPUT_SHARD_COUNT": "3",
            "INPUT_TIMEOUT_MULTIPLIER": "4",
            "INPUT_EXCLUDE_GLOBS": " , a.rs, , b.rs,, ",
            "INPUT_EXTRA_ARGS": '--all-features --output "report dir"',
            "FAKE_CARGO_EXIT": str(tool_exit),
        }
        code, stdout, _ = child.run(values, as_module=as_module)
        assert code == expected, (
            "Cargo exit classification must preserve the informational outcome contract"
        )
        assert child.record()["argv"] == [
            "mutants",
            "--in-place",
            "--timeout-multiplier",
            "4",
            "--dir",
            "crate",
            "--shard",
            "1/3",
            "--file",
            "src/a.rs",
            "--file",
            "crate/src/a.rs",
            "--file",
            "src/b.rs",
            "--file",
            "crate/src/b.rs",
            "--exclude",
            "a.rs",
            "--exclude",
            "b.rs",
            "--all-features",
            "--output",
            "report dir",
        ], "Cargo must receive the complete ordered invocation arguments"
        assert f"mutation_cargo_exit_code={tool_exit}" in stdout, (
            "The existing exit-code event must remain observable"
        )
        assert "mutation_cargo_outcome=" in stdout, (
            "The existing outcome event must remain observable"
        )

    @pytest.mark.parametrize("as_module", [False, True])
    def test_flat_cli_overrides_grouped_environment(
        self, child: _Child, *, as_module: bool
    ) -> None:
        """Grouping target fields preserves the flat CLI and its precedence."""
        values = {
            "INPUT_FILES": "src/env.rs",
            "INPUT_DIR": "env-crate",
            "INPUT_SHARD": "0",
            "INPUT_SHARD_COUNT": "1",
            "INPUT_TIMEOUT_MULTIPLIER": "3",
            "INPUT_EXCLUDE_GLOBS": "env.rs",
            "INPUT_EXTRA_ARGS": "--all-features",
            "INPUT_RUSTFLAGS": "-Z old",
            "INPUT_ALLOW_NO_MUTANTS": "true",
            "CARGO_ENCODED_RUSTFLAGS": "-Z\x1fcodegen-backend=cranelift",
        }
        arguments = (
            "--files=src/cli.rs",
            "--target-dir=cli-crate",
            "--shard=2",
            "--shard-count=4",
            "--timeout-multiplier=5",
            "--exclude-globs=cli.rs",
            "--extra-args=--no-shuffle",
            "--rustflags=-D warnings -C opt-level=2",
            "--allow-no-mutants=false",
        )
        code, _, _ = child.run(values, as_module=as_module, arguments=arguments)
        assert code == 0, (
            "Flat CLI arguments must override grouped environment defaults"
        )
        assert child.record()["argv"] == [
            "mutants",
            "--in-place",
            "--timeout-multiplier",
            "5",
            "--dir",
            "cli-crate",
            "--shard",
            "2/4",
            "--output",
            "cli-crate",
            "--file",
            "src/cli.rs",
            "--file",
            "cli-crate/src/cli.rs",
            "--exclude",
            "cli.rs",
            "--no-shuffle",
        ], "Flat CLI options must retain Cargo argument ordering"
        assert child.record()["env"] == {"RUSTFLAGS": "-D warnings -C opt-level=2"}, (
            "CLI replacement must reach the child literally and remove encoded flags"
        )

    @pytest.mark.parametrize("as_module", [False, True], ids=["script", "module"])
    @pytest.mark.parametrize(
        "case",
        [
            (0, 0, "shard-count must be at least 1, got 0"),
            (0, -1, "shard-count must be at least 1, got -1"),
            (-1, 2, "shard must be in [0, 2), got -1"),
            (2, 2, "shard must be in [0, 2), got 2"),
            (3, 2, "shard must be in [0, 2), got 3"),
        ],
        ids=["zero-count", "negative-count", "negative-index", "end-index", "past-end"],
    )
    def test_invalid_cli_shard_fails_before_cargo_lookup(
        self, child: _Child, *, as_module: bool, case: tuple[int, int, str]
    ) -> None:
        """Both workflow entrypoints preserve shard usage diagnostics and status."""
        shard, count, message = case
        code, stdout, stderr = child.run(
            {"INPUT_SHARD": str(shard), "INPUT_SHARD_COUNT": str(count)},
            as_module=as_module,
        )
        assert code == 1, "Invalid shard inputs must preserve the usage-error status"
        assert stderr == f"automerge_status=error\nautomerge_error={message}\n", (
            "The adapter must report the original shard validation diagnostic"
        )
        assert stdout == "", "An invalid target must not report a Cargo command"
        assert not (child.root / "record.json").exists(), (
            "Invalid workflow inputs must fail before invoking Cargo"
        )


@pytest.mark.parametrize("as_module", [False, True], ids=["script", "module"])
def test_malformed_extra_arguments_fail_before_cargo(
    child: _Child, *, as_module: bool
) -> None:
    """Both executable entrypoints report malformed quoting without a Cargo child."""
    code, stdout, stderr = child.run(
        {"INPUT_EXTRA_ARGS": '"unfinished'}, as_module=as_module
    )
    assert code == 1, "Malformed quoting must retain the usage-error exit status"
    assert stderr == "automerge_status=error\nautomerge_error=No closing quotation\n", (
        "The adapter must report the shell parsing diagnostic"
    )
    assert stdout == "", "Malformed quoting must not report a Cargo command"
    assert not (child.root / "record.json").exists(), (
        "Malformed quoting must fail before executing Cargo"
    )
