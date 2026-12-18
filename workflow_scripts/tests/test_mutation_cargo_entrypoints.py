"""Exercise mutation runner script and module entrypoints with fake Cargo.

The shared native recorder checks real subprocess arguments and event ordering
without running a compiler. Outcome decisions and explicit dependency injection
are covered separately by ``test_mutation_cargo_outcome``.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest

from workflow_scripts.tests.mutation_cargo_fixture import (
    _mapping,
    install_recording_cargo,
)

ROOT = pathlib.Path(__file__).resolve().parents[2]


class _RecordingChild:
    """Launch one entrypoint with an isolated fake Cargo executable."""

    def __init__(self, root: pathlib.Path, bin_dir: pathlib.Path) -> None:
        """Retain the isolated paths used to launch and inspect the child."""
        self.root = root
        self.bin_dir = bin_dir

    def run(
        self,
        *,
        as_module: bool,
        cargo_exit: int,
        rustflags: str = "",
        allow_no_mutants: str = "false",
    ) -> tuple[int, str, str]:
        """Run the selected entrypoint with explicit workflow environment."""
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("INPUT_")
        }
        environment.update(
            {
                "PATH": str(self.bin_dir) + os.pathsep + environment.get("PATH", ""),
                "PYTHONPATH": str(ROOT),
                "RECORD": str(self.root / "record.json"),
                "FAKE_CARGO_EXIT": str(cargo_exit),
                "INPUT_RUSTFLAGS": rustflags,
                "INPUT_ALLOW_NO_MUTANTS": allow_no_mutants,
            }
        )
        entry = (
            ["-m", "workflow_scripts.mutation_run_cargo"]
            if as_module
            else [str(ROOT / "workflow_scripts/mutation_run_cargo.py")]
        )
        with subprocess.Popen(  # noqa: S603 - fixed Python helper and test arguments.
            [sys.executable, *entry],
            env=environment,
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as process:
            stdout, stderr = process.communicate()
            return process.returncode, stdout, stderr

    def record(self) -> dict[str, object]:
        """Read the fake command's bounded argv and environment observation."""
        return _mapping(
            json.loads((self.root / "record.json").read_text(encoding="utf-8"))
        )


@pytest.fixture
def recording_child(tmp_path: pathlib.Path) -> _RecordingChild:
    """Install a Cargo recorder that never invokes a compiler or network.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Isolated source and recorder directory owned by this test.

    Returns
    -------
    _RecordingChild
        Launcher and observation paths for one entrypoint invocation.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    install_recording_cargo(bin_dir, ())
    return _RecordingChild(tmp_path, bin_dir)


def _install_empty_inventory_cargo(bin_dir: pathlib.Path) -> None:
    """Replace the local recorder with a portable empty inventory writer."""
    source = (
        "import pathlib\n"
        "pathlib.Path('mutants.out').mkdir(exist_ok=True)\n"
        "pathlib.Path('mutants.out/mutants.json').write_text('[]')\n"
    )
    if os.name == "nt":
        recorder = bin_dir / "cargo_recorder.py"
        recorder.write_text(source, encoding="utf-8")
        (bin_dir / "cargo.cmd").write_text(
            f'@"{sys.executable}" "{recorder}" %*\n', encoding="utf-8"
        )
    else:
        cargo = bin_dir / "cargo"
        cargo.write_text(f"#!{sys.executable}\n" + source, encoding="utf-8")
        cargo.chmod(0o700)


@pytest.mark.parametrize("as_module", [False, True], ids=["script", "module"])
@pytest.mark.parametrize(
    "case",
    [
        (0, 0, ["mutation_cargo_inventory=readable"]),
        (2, 0, []),
        (3, 0, []),
        (4, 4, []),
        (70, 70, []),
    ],
    ids=[
        "all-caught",
        "missed",
        "timeouts",
        "baseline-failure",
        "internal-error",
    ],
)
def test_entrypoints_preserve_outcome_events_and_exit_status(
    recording_child: _RecordingChild,
    case: tuple[int, int, list[str]],
    *,
    as_module: bool,
) -> None:
    """Both entrypoints report inventory only for the successful tool code.

    Parameters
    ----------
    recording_child : _RecordingChild
        Native recorder and isolated subprocess environment.
    case : tuple[int, int, list[str]]
        Tool status, expected process status, and inventory events.
    as_module : bool
        Selects module execution instead of the script path.
    """
    tool_exit, expected_status, inventory_events = case
    code, stdout, stderr = recording_child.run(
        as_module=as_module, cargo_exit=tool_exit
    )
    assert code == expected_status, (
        "The runner must preserve cargo-mutants status policy"
    )
    assert stderr == "", "Informative and tool failures must keep diagnostics on stdout"
    meaning = {
        0: "all mutants caught",
        2: "missed mutants",
        3: "test timeouts",
        4: "baseline tests failing",
        70: "internal error",
    }[tool_exit]
    assert stdout.splitlines() == [
        (
            'mutation_cargo_command=["cargo", "mutants", "--in-place", '
            '"--timeout-multiplier", "3"]'
        ),
        "mutation_cargo_rustflags_mode=inherited",
        f"mutation_cargo_exit_code={tool_exit}",
        *inventory_events,
        f"mutation_cargo_outcome={meaning}",
    ], "Command, mode, exit, optional inventory and outcome order must remain stable"
    assert recording_child.record() == {
        "argv": ["mutants", "--in-place", "--timeout-multiplier", "3"],
        "env": {},
    }, "The fake must observe ordinary arguments and no selected environment values"


@pytest.mark.parametrize("as_module", [False, True], ids=["script", "module"])
def test_entrypoints_reject_a_disallowed_empty_inventory(
    recording_child: _RecordingChild, *, as_module: bool
) -> None:
    """Run the script and module entrypoints with Rustflags and empty output.

    Parameters
    ----------
    recording_child : _RecordingChild
        Native recorder and isolated subprocess environment.
    as_module : bool
        Select module execution instead of the script path.
    """
    _install_empty_inventory_cargo(recording_child.bin_dir)
    code, stdout, stderr = recording_child.run(
        as_module=as_module,
        cargo_exit=0,
        rustflags="-D warnings",
        allow_no_mutants="false",
    )
    assert code == 1, "A disallowed empty inventory must fail the entrypoint"
    assert stderr == "", "The empty-inventory decision is reported on stdout"
    assert "mutation_cargo_rustflags_mode=override" in stdout, (
        "The entrypoint must receive INPUT_RUSTFLAGS"
    )
    assert "mutation_cargo_inventory=readable" in stdout, (
        "The recorder's empty inventory must be read successfully"
    )
    assert "mutation_cargo_outcome=no mutants found" in stdout, (
        "The outcome must identify the empty inventory"
    )
    assert "::error title=Mutation testing::no mutants were found" in stdout, (
        "The disallowed empty inventory must produce its error annotation"
    )
